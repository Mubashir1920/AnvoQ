"""
Multi-KB Retrieval Pipeline — adapted from the multi_kb_retriever.py
prototype. Kept framework-agnostic on purpose (build-spec.md §9): LangChain
only wraps this via a thin BaseRetriever adapter in chat_chain.py.

  1. Fan out to each selected KB's Qdrant collection (parallel)
  2. Within each KB: dense (OpenRouter embedding) + sparse (BM25, computed by
     Qdrant Cloud Inference from the raw query text) search -> RRF fusion,
     done server-side by Qdrant in a single query_points() call via
     Prefetch + FusionQuery
  3. Across KBs: pool all candidates -> cross-encoder rerank -> final top-N
  4. Attach {kb_id, kb_name, document_id} to every chunk for citations
"""

import asyncio
from dataclasses import dataclass, field
from typing import Any

from qdrant_client import AsyncQdrantClient
from qdrant_client import models as qmodels

from app.services.model_singletons import SPARSE_MODEL, EmbeddingService, RerankerService

PER_KB_TOP_K = 10
FINAL_TOP_N = 10
# Chunks scoring below this are dropped as irrelevant, so a question the KBs
# don't cover gets no context (and an "I don't know") instead of loosely
# related chunks. The reranker (OpenRouter nvidia/nemotron-3.5-rerank-8b)
# returns a relevance_score in 0..1, but its scale is heavily compressed —
# 0.5 would drop everything.
#
# Calibrated 2026-12-16 against the live "Company Wide Policies and
# Procedures" KB (hybrid search top-10, then rerank):
#   - on-topic questions: the answering chunk scored 0.10-0.17, supporting
#     chunks 0.05-0.07
#   - off-topic / not-in-KB questions (leave, resignation, dress code, capital
#     of France, baking): best chunk scored 0.024-0.051
# 0.06 sits above every off-topic score seen while keeping every answering
# chunk. The gap is narrow (0.051 vs 0.06), so recalibrate if real queries
# show too much or too little getting through — and re-check entirely if the
# reranker model changes: this number is specific to one model's scores.
RERANK_SCORE_THRESHOLD = 0.06


@dataclass
class RetrievedChunk:
    text: str
    kb_id: str
    kb_name: str
    document_id: str
    document_title: str
    chunk_id: str
    score: float = 0.0
    metadata: dict[str, Any] = field(default_factory=dict)


class KBSearcher:
    """Hybrid search within a single KB's Qdrant collection. Dense+sparse
    fusion (RRF) runs server-side in Qdrant via Prefetch + FusionQuery, so
    each KB costs one round trip instead of two-plus-client-side-merge."""

    def __init__(self, qdrant: AsyncQdrantClient):
        self.qdrant = qdrant

    async def search(
        self,
        kb_id: str,
        kb_name: str,
        query: str,
        query_dense: list[float],
        top_k: int = PER_KB_TOP_K,
    ) -> list[RetrievedChunk]:
        collection = f"kb_{kb_id}"

        result = await self.qdrant.query_points(
            collection_name=collection,
            prefetch=[
                qmodels.Prefetch(
                    query=query_dense,
                    using="dense",
                    limit=top_k,
                ),
                qmodels.Prefetch(
                    query=qmodels.Document(text=query, model=SPARSE_MODEL),
                    using="sparse",
                    limit=top_k,
                ),
            ],
            query=qmodels.FusionQuery(fusion=qmodels.Fusion.RRF),
            limit=top_k,
            with_payload=True,
        )

        return [self._to_chunk(p, kb_id, kb_name) for p in result.points]

    @staticmethod
    def _to_chunk(point, kb_id: str, kb_name: str) -> RetrievedChunk:
        payload = point.payload or {}
        return RetrievedChunk(
            text=payload.get("text", ""),
            kb_id=kb_id,
            kb_name=kb_name,
            document_id=payload.get("document_id", ""),
            document_title=payload.get("document_title", ""),
            chunk_id=str(point.id),
            metadata=payload,
        )


class MultiKBRetriever:
    """Fans out across KBs, pools, reranks, returns final context.
    embedder/reranker are the shared app-startup singletons; both are native
    async HTTP calls to hosted APIs (OpenRouter embeddings and reranking),
    so they're awaited directly."""

    def __init__(
        self,
        qdrant: AsyncQdrantClient,
        embedder: EmbeddingService,
        reranker: RerankerService,
    ):
        self.searcher = KBSearcher(qdrant)
        self.embedder = embedder
        self.reranker = reranker

    async def retrieve(
        self,
        query: str,
        kbs: list[dict],  # [{"id": ..., "name": ...}, ...]
        final_n: int = FINAL_TOP_N,
    ) -> list[RetrievedChunk]:
        query_dense = await self.embedder.embed_query(query)

        tasks = [self.searcher.search(kb["id"], kb["name"], query, query_dense) for kb in kbs]
        per_kb_results = await asyncio.gather(*tasks)

        pooled: list[RetrievedChunk] = [c for kb_result in per_kb_results for c in kb_result]
        if not pooled:
            return []

        # Always rerank, even when the pool already fits within final_n —
        # reranking is also what decides *relevance*, not just order. Skipping
        # it for a small pool used to let every candidate through unfiltered,
        # including weak, off-topic matches from a KB that just doesn't have
        # the answer.
        scores = await self.reranker.compute_scores(query, [c.text for c in pooled])
        for chunk, score in zip(pooled, scores):
            chunk.score = score

        pooled.sort(key=lambda c: c.score, reverse=True)
        relevant = [c for c in pooled if c.score >= RERANK_SCORE_THRESHOLD]
        return relevant[:final_n]
