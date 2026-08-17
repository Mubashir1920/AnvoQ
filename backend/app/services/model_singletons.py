"""
BGE-M3 embedder (local) + NVIDIA-hosted reranking NIM, loaded/constructed
once at app startup and shared between ingestion and query-time embedding
(build-spec.md §5.1, §9). FlagEmbedding (embedding only) is not async-native
— callers must wrap those calls in asyncio.to_thread(). The reranker is a
hosted API call over httpx and is natively async — no to_thread needed.
"""

import httpx
from FlagEmbedding import BGEM3FlagModel

EMBED_BATCH_SIZE = 16

NVIDIA_RERANK_ENDPOINT = "https://ai.api.nvidia.com/v1/retrieval/nvidia/reranking"
NVIDIA_RERANK_BATCH_SIZE = 32


class EmbeddingService:
    """Wraps BGE-M3 for dense + sparse embedding of both ingestion chunks and queries."""

    def __init__(self):
        self.model = BGEM3FlagModel("BAAI/bge-m3", use_fp16=True)

    def embed_batch(self, texts: list[str], batch_size: int = EMBED_BATCH_SIZE) -> dict:
        out = self.model.encode(
            texts,
            batch_size=batch_size,
            return_dense=True,
            return_sparse=True,
            return_colbert_vecs=False,  # skipped for MVP, see build-spec.md §6
        )
        return {"dense": out["dense_vecs"], "sparse": out["lexical_weights"]}

    def embed_query(self, query: str) -> dict:
        result = self.embed_batch([query], batch_size=1)
        return {"dense": result["dense"][0], "sparse": result["sparse"][0]}


class RerankerService:
    """Cross-encoder reranker — scores (query, chunk) pairs fresh, no KB bias.
    Backed by NVIDIA's hosted NeMo Retriever reranking NIM rather than a
    locally-loaded model: query-time reranking is now a network round trip
    to purpose-built GPU inference instead of a CPU-bound forward pass
    through bge-reranker-v2-m3 (which took 44-123s locally on this machine
    for a realistic pool of chunks — see chat latency investigation)."""

    def __init__(self, http_client: httpx.AsyncClient, api_key: str, model: str):
        self._http = http_client
        self._api_key = api_key
        self._model = model

    async def compute_scores(self, query: str, texts: list[str]) -> list[float]:
        if not texts:
            return []

        scores: list[float] = [0.0] * len(texts)
        for start in range(0, len(texts), NVIDIA_RERANK_BATCH_SIZE):
            batch = texts[start : start + NVIDIA_RERANK_BATCH_SIZE]
            response = await self._http.post(
                NVIDIA_RERANK_ENDPOINT,
                headers={"Authorization": f"Bearer {self._api_key}"},
                json={
                    "model": self._model,
                    "query": {"text": query},
                    "passages": [{"text": text} for text in batch],
                },
            )
            response.raise_for_status()
            for ranking in response.json()["rankings"]:
                scores[start + ranking["index"]] = float(ranking["logit"])

        return scores


class ModelSingletons:
    """Holds the process-wide embedder/reranker instances. Instantiated once
    in FastAPI's lifespan and stored on app.state — never per-request."""

    def __init__(self, http_client: httpx.AsyncClient, nvidia_api_key: str, nvidia_rerank_model: str):
        self.embedder = EmbeddingService()
        self.reranker = RerankerService(http_client, nvidia_api_key, nvidia_rerank_model)
