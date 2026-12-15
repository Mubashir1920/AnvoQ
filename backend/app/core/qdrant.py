from functools import lru_cache

from qdrant_client import AsyncQdrantClient

from app.config import get_settings


@lru_cache
def get_qdrant_client() -> AsyncQdrantClient:
    settings = get_settings()
    # cloud_inference=True makes the cluster turn models.Document(text=...)
    # into BM25 sparse vectors server-side. Without it, qdrant-client tries to
    # run the model locally via fastembed (not installed) and fails.
    return AsyncQdrantClient(url=settings.qdrant_url, api_key=settings.qdrant_api_key, cloud_inference=True)
