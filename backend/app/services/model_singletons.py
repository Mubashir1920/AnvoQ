"""
Hosted embedder (OpenRouter) + NVIDIA-hosted reranking NIM, constructed once
at app startup and shared between ingestion and query-time embedding
(build-spec.md §5.1, §9). Nothing runs locally: both are async HTTP calls
over one shared httpx client, so no asyncio.to_thread is needed.

The embedder only produces the *dense* vector. The *sparse* (BM25) vector is
computed server-side by Qdrant Cloud Inference — callers hand Qdrant the raw
text as models.Document(model=SPARSE_MODEL); see ingestion.py / retriever.py.
"""

import asyncio
import logging
import time

import httpx

logger = logging.getLogger(__name__)

OPENROUTER_EMBEDDINGS_URL = "https://openrouter.ai/api/v1/embeddings"
# nvidia/nemotron-3.5-embed-1b returns 2048-dim vectors. If the embedding
# model changes, this changes with it — and every KB collection must be
# recreated and re-ingested (scripts/reindex_all.py), since vectors from two
# different models aren't comparable.
DENSE_DIM = 2048
# 64 inputs per request was verified to work against the free endpoint; larger
# batches mean fewer requests against OpenRouter's per-minute free-tier limit.
EMBED_BATCH_SIZE = 64
# Free-tier OpenRouter models are rate-limited (429) and occasionally
# overloaded (5xx); retry those with backoff rather than failing an ingestion.
EMBED_MAX_RETRIES = 5
EMBED_RETRY_BASE_SECONDS = 2.0
EMBED_RETRY_MAX_SECONDS = 60.0

# BM25 sparse vectors, computed inside the Qdrant Cloud cluster.
SPARSE_MODEL = "qdrant/bm25"

# Endpoint is model-specific on NVIDIA's hosted NIM. The generic
# .../nvidia/reranking route (and every nv-rerank-qa-mistral-4b* / older
# llama-3.2-nv-rerankqa endpoint) was retired by NVIDIA in Aug 2026 — they now
# 404/410. llama-nemotron-rerank-vl-1b-v2 is the current hosted reranker; keep
# this URL in sync with settings.nvidia_rerank_model if the model changes.
NVIDIA_RERANK_ENDPOINT = (
    "https://ai.api.nvidia.com/v1/retrieval/nvidia/llama-nemotron-rerank-vl-1b-v2/reranking"
)
NVIDIA_RERANK_BATCH_SIZE = 32


class EmbeddingError(RuntimeError):
    pass


class EmbeddingService:
    """Dense embeddings via OpenRouter's OpenAI-compatible /embeddings API.

    The Nemotron embedder is asymmetric: input_type "passage" for document
    chunks, "query" for user questions. Omitting input_type was verified to
    behave like "query", so passages must set it explicitly or retrieval
    quality drops."""

    def __init__(self, http_client: httpx.AsyncClient, api_key: str, model: str):
        self._http = http_client
        self._api_key = api_key
        self._model = model

    async def _embed(self, texts: list[str], input_type: str) -> list[list[float]]:
        body = {"model": self._model, "input": texts, "input_type": input_type}
        headers = {"Authorization": f"Bearer {self._api_key}"}

        for attempt in range(EMBED_MAX_RETRIES + 1):
            response = await self._http.post(
                OPENROUTER_EMBEDDINGS_URL, headers=headers, json=body, timeout=120.0
            )
            if response.status_code == 429 and _is_quota_exhausted(response):
                # Free-tier daily quota (resets at 00:00 UTC) — backing off for
                # seconds can't help, so fail fast with the provider's message.
                raise EmbeddingError(f"Embedding quota exhausted: {_error_message(response)}")
            retryable = response.status_code == 429 or response.status_code >= 500
            if retryable and attempt < EMBED_MAX_RETRIES:
                delay = _retry_delay(response, attempt)
                logger.warning(
                    "Embedding request got HTTP %s; retrying in %.1fs (attempt %d/%d)",
                    response.status_code, delay, attempt + 1, EMBED_MAX_RETRIES,
                )
                await asyncio.sleep(delay)
                continue
            response.raise_for_status()

            payload = response.json()
            # OpenRouter can return 200 with an error object instead of data
            # (e.g. upstream provider failure) — surface it rather than KeyError.
            if "data" not in payload:
                raise EmbeddingError(f"Embedding API returned no data: {payload.get('error', payload)}")
            data = sorted(payload["data"], key=lambda d: d["index"])
            if len(data) != len(texts):
                raise EmbeddingError(f"Embedding API returned {len(data)} vectors for {len(texts)} inputs")
            return [d["embedding"] for d in data]

        raise EmbeddingError("Embedding retries exhausted")  # unreachable: last attempt raises above

    async def embed_passages(self, texts: list[str]) -> list[list[float]]:
        vectors: list[list[float]] = []
        for start in range(0, len(texts), EMBED_BATCH_SIZE):
            vectors.extend(await self._embed(texts[start : start + EMBED_BATCH_SIZE], "passage"))
        return vectors

    async def embed_query(self, query: str) -> list[float]:
        return (await self._embed([query], "query"))[0]


def _is_quota_exhausted(response: httpx.Response) -> bool:
    """True for OpenRouter's daily free-model quota (50/day without credits,
    1000/day with), as opposed to a short-lived per-minute limit worth
    retrying. Its X-RateLimit-Reset is an epoch-ms timestamp; anything
    further out than our longest backoff is treated as non-retryable."""
    reset = response.headers.get("x-ratelimit-reset")
    if response.headers.get("x-ratelimit-remaining") != "0" or not reset:
        return False
    try:
        return float(reset) / 1000 - time.time() > EMBED_RETRY_MAX_SECONDS
    except ValueError:
        return False


def _error_message(response: httpx.Response) -> str:
    try:
        return response.json()["error"]["message"]
    except (ValueError, KeyError, TypeError):
        return response.text[:300]


def _retry_delay(response: httpx.Response, attempt: int) -> float:
    retry_after = response.headers.get("retry-after")
    if retry_after:
        try:
            return min(float(retry_after), EMBED_RETRY_MAX_SECONDS)
        except ValueError:
            pass
    return min(EMBED_RETRY_BASE_SECONDS * (2**attempt), EMBED_RETRY_MAX_SECONDS)


class RerankerService:
    """Cross-encoder reranker — scores (query, chunk) pairs fresh, no KB bias.
    Backed by NVIDIA's hosted NeMo Retriever reranking NIM
    (llama-nemotron-rerank-vl-1b-v2) rather than a locally-loaded model:
    query-time reranking is a network round trip to purpose-built GPU
    inference instead of a CPU-bound forward pass through bge-reranker-v2-m3
    (which took 44-123s locally on this machine for a realistic pool of
    chunks — see chat latency investigation). The model returns a raw logit
    per passage (see RERANK_SCORE_THRESHOLD in retriever.py), not a
    probability."""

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
                    # Query+passage pairs over the model's token limit are
                    # trimmed from the passage tail rather than 400ing.
                    "truncate": "END",
                },
            )
            response.raise_for_status()
            for ranking in response.json()["rankings"]:
                scores[start + ranking["index"]] = float(ranking["logit"])

        return scores


class ModelSingletons:
    """Holds the process-wide embedder/reranker instances. Instantiated once
    in FastAPI's lifespan and stored on app.state — never per-request."""

    def __init__(
        self,
        http_client: httpx.AsyncClient,
        openrouter_api_key: str,
        openrouter_embed_model: str,
        nvidia_api_key: str,
        nvidia_rerank_model: str,
    ):
        self.embedder = EmbeddingService(http_client, openrouter_api_key, openrouter_embed_model)
        self.reranker = RerankerService(http_client, nvidia_api_key, nvidia_rerank_model)
