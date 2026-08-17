from fastapi import Request

from app.services.model_singletons import EmbeddingService, RerankerService


def get_embedder(request: Request) -> EmbeddingService:
    return request.app.state.models.embedder


def get_reranker(request: Request) -> RerankerService:
    return request.app.state.models.reranker
