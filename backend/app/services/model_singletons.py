"""
BGE-M3 embedder (local) + NVIDIA-hosted reranking NIM, constructed once at
app startup and shared between ingestion and query-time embedding
(build-spec.md §5.1, §9). The embedder itself lazy-loads its model weights on
first use and unloads them again after a period of idleness — see
EmbeddingService.IDLE_UNLOAD_SECONDS below. FlagEmbedding (embedding only) is
not async-native — callers must wrap those calls in asyncio.to_thread(). The
reranker is a hosted API call over httpx and is natively async — no
to_thread needed.
"""

import ctypes
import gc
import logging
import threading
import time

import httpx
from FlagEmbedding import BGEM3FlagModel

logger = logging.getLogger(__name__)

EMBED_BATCH_SIZE = 16

# This deployment is checked rarely (demo, not sustained production traffic),
# and BGE-M3 holds ~3GB resident once loaded — not worth paying that
# footprint 24/7 for occasional use. The model loads lazily on first use
# instead of at process startup, and idle_unload() (called periodically from
# main.py's lifespan) drops it again after a stretch of no requests, trading
# a few seconds of reload latency on the next request after idle for a low
# baseline RSS the rest of the time.
IDLE_UNLOAD_SECONDS = 15 * 60

# Endpoint is model-specific on NVIDIA's hosted NIM. The generic
# .../nvidia/reranking route (and every nv-rerank-qa-mistral-4b* / older
# llama-3.2-nv-rerankqa endpoint) was retired by NVIDIA in Aug 2026 — they now
# 404/410. llama-nemotron-rerank-vl-1b-v2 is the current hosted reranker; keep
# this URL in sync with settings.nvidia_rerank_model if the model changes.
NVIDIA_RERANK_ENDPOINT = (
    "https://ai.api.nvidia.com/v1/retrieval/nvidia/llama-nemotron-rerank-vl-1b-v2/reranking"
)
NVIDIA_RERANK_BATCH_SIZE = 32


class EmbeddingService:
    """Wraps BGE-M3 for dense + sparse embedding of both ingestion chunks and
    queries. Loaded lazily and unloaded again after idle — see
    IDLE_UNLOAD_SECONDS above. _lock guards load/unload since embed_batch runs
    off the event loop via asyncio.to_thread (retriever.py, ingestion.py), so
    a request thread and the idle-unload background task can race."""

    def __init__(self):
        self._model: BGEM3FlagModel | None = None
        self._lock = threading.Lock()
        self._last_used = time.monotonic()

    def _ensure_loaded(self) -> BGEM3FlagModel:
        with self._lock:
            if self._model is None:
                logger.info("Loading BGE-M3 (first use or reload after idle unload)")
                self._model = BGEM3FlagModel("BAAI/bge-m3", use_fp16=True)
            self._last_used = time.monotonic()
            return self._model

    def embed_batch(self, texts: list[str], batch_size: int = EMBED_BATCH_SIZE) -> dict:
        model = self._ensure_loaded()
        out = model.encode(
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

    def idle_unload(self) -> bool:
        """Drops the model if idle past IDLE_UNLOAD_SECONDS. Safe to call
        concurrently with an in-flight embed_batch: clearing self._model here
        doesn't affect a call already holding its own reference via the local
        `model` variable in _ensure_loaded/embed_batch — Python's refcounting
        keeps that object alive until the in-flight call finishes with it.
        Returns True if it actually unloaded something, for logging."""
        with self._lock:
            if self._model is not None and time.monotonic() - self._last_used > IDLE_UNLOAD_SECONDS:
                self._model = None
                gc.collect()
                return True
        return False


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

    def __init__(self, http_client: httpx.AsyncClient, nvidia_api_key: str, nvidia_rerank_model: str):
        self.embedder = EmbeddingService()
        self.reranker = RerankerService(http_client, nvidia_api_key, nvidia_rerank_model)
