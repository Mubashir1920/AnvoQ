"""
Hosted embedder + reranker, both via OpenRouter, constructed once at app
startup and shared between ingestion and query-time retrieval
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
OPENROUTER_RERANK_URL = "https://openrouter.ai/api/v1/rerank"
# nvidia/nemotron-3.5-embed-1b returns 2048-dim vectors. If the embedding
# model changes, this changes with it — and every KB collection must be
# recreated and re-ingested (scripts/reindex_all.py), since vectors from two
# different models aren't comparable.
DENSE_DIM = 2048
# 64 inputs per request was verified to work against the free endpoint; larger
# batches mean fewer requests against OpenRouter's free-tier limits.
EMBED_BATCH_SIZE = 64
# Free-tier OpenRouter models are rate-limited (429) and occasionally
# overloaded (5xx); retry those with backoff rather than failing outright.
MAX_RETRIES = 5
RETRY_BASE_SECONDS = 2.0
RETRY_MAX_SECONDS = 60.0

# BM25 sparse vectors, computed inside the Qdrant Cloud cluster.
SPARSE_MODEL = "qdrant/bm25"


class ModelAPIError(RuntimeError):
    pass


async def _post_openrouter(
    http: httpx.AsyncClient, url: str, api_key: str, body: dict, what: str
) -> dict:
    """POSTs to an OpenRouter endpoint with retry on 429/5xx. A 429 from the
    *daily* free-model quota fails fast instead — backing off for seconds
    can't help when the reset is hours away."""
    headers = {"Authorization": f"Bearer {api_key}"}
    for attempt in range(MAX_RETRIES + 1):
        response = await http.post(url, headers=headers, json=body, timeout=120.0)
        if response.status_code == 429 and _is_quota_exhausted(response):
            raise ModelAPIError(f"{what} quota exhausted: {_error_message(response)}")
        retryable = response.status_code == 429 or response.status_code >= 500
        if retryable and attempt < MAX_RETRIES:
            delay = _retry_delay(response, attempt)
            logger.warning(
                "%s request got HTTP %s; retrying in %.1fs (attempt %d/%d)",
                what, response.status_code, delay, attempt + 1, MAX_RETRIES,
            )
            await asyncio.sleep(delay)
            continue
        response.raise_for_status()
        return response.json()
    raise ModelAPIError(f"{what} retries exhausted")  # unreachable: last attempt raises above


def _is_quota_exhausted(response: httpx.Response) -> bool:
    """True for OpenRouter's daily free-model quota (50/day without credits,
    1000/day with), as opposed to a short-lived per-minute limit worth
    retrying. Its X-RateLimit-Reset is an epoch-ms timestamp; anything
    further out than our longest backoff is treated as non-retryable."""
    reset = response.headers.get("x-ratelimit-reset")
    if response.headers.get("x-ratelimit-remaining") != "0" or not reset:
        return False
    try:
        return float(reset) / 1000 - time.time() > RETRY_MAX_SECONDS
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
            return min(float(retry_after), RETRY_MAX_SECONDS)
        except ValueError:
            pass
    return min(RETRY_BASE_SECONDS * (2**attempt), RETRY_MAX_SECONDS)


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
        payload = await _post_openrouter(
            self._http,
            OPENROUTER_EMBEDDINGS_URL,
            self._api_key,
            {"model": self._model, "input": texts, "input_type": input_type},
            "Embedding",
        )
        # OpenRouter can return 200 with an error object instead of data
        # (e.g. upstream provider failure) — surface it rather than KeyError.
        if "data" not in payload:
            raise ModelAPIError(f"Embedding API returned no data: {payload.get('error', payload)}")
        data = sorted(payload["data"], key=lambda d: d["index"])
        if len(data) != len(texts):
            raise ModelAPIError(f"Embedding API returned {len(data)} vectors for {len(texts)} inputs")
        return [d["embedding"] for d in data]

    async def embed_passages(self, texts: list[str]) -> list[list[float]]:
        vectors: list[list[float]] = []
        for start in range(0, len(texts), EMBED_BATCH_SIZE):
            vectors.extend(await self._embed(texts[start : start + EMBED_BATCH_SIZE], "passage"))
        return vectors

    async def embed_query(self, query: str) -> list[float]:
        return (await self._embed([query], "query"))[0]


class RerankerService:
    """Cross-encoder reranker — scores (query, chunk) pairs fresh, no KB bias.
    Via OpenRouter's Cohere-style /rerank API. Replaced NVIDIA's hosted NIM
    after NVIDIA retired llama-nemotron-rerank-vl-1b-v2 (410 Gone from
    2026-11-16). Returns a relevance_score in 0..1 per document — see
    RERANK_SCORE_THRESHOLD in retriever.py, which is specific to this model's
    score distribution."""

    def __init__(self, http_client: httpx.AsyncClient, api_key: str, model: str):
        self._http = http_client
        self._api_key = api_key
        self._model = model

    async def compute_scores(self, query: str, texts: list[str]) -> list[float]:
        if not texts:
            return []

        # One request for the whole pool: it's at most PER_KB_TOP_K per
        # selected KB, and every request counts against the free-tier quota.
        payload = await _post_openrouter(
            self._http,
            OPENROUTER_RERANK_URL,
            self._api_key,
            {"model": self._model, "query": query, "documents": texts},
            "Rerank",
        )
        if "results" not in payload:
            raise ModelAPIError(f"Rerank API returned no results: {payload.get('error', payload)}")

        scores: list[float] = [0.0] * len(texts)
        for result in payload["results"]:
            scores[result["index"]] = float(result["relevance_score"])
        return scores


class ModelSingletons:
    """Holds the process-wide embedder/reranker instances. Instantiated once
    in FastAPI's lifespan and stored on app.state — never per-request."""

    def __init__(
        self,
        http_client: httpx.AsyncClient,
        openrouter_api_key: str,
        openrouter_embed_model: str,
        openrouter_rerank_model: str,
    ):
        self.embedder = EmbeddingService(http_client, openrouter_api_key, openrouter_embed_model)
        self.reranker = RerankerService(http_client, openrouter_api_key, openrouter_rerank_model)
