"""
Multi-KB Retrieval Pipeline — adapted from the multi_kb_retriever.py
prototype. Kept framework-agnostic on purpose (build-spec.md §9): LangChain
only wraps this via a thin BaseRetriever adapter in chat_chain.py.

  1. Fan out to each selected KB's Qdrant collection (parallel)
  2. Within each KB: dense + sparse search -> RRF fusion, done server-side by
     Qdrant in a single query_points() call via Prefetch + FusionQuery
  3. Across KBs: pool all candidates -> cross-encoder rerank -> final top-N
  4. Attach {kb_id, kb_name, document_id} to every chunk for citations
"""

import asyncio
from dataclasses import dataclass, field
from typing import Any

from qdrant_client import AsyncQdrantClient
from qdrant_client import models as qmodels

from app.services.model_singletons import EmbeddingService, RerankerService

PER_KB_TOP_K = 10
FINAL_TOP_N = 10
# The reranker (NVIDIA llama-nemotron-rerank-vl-1b-v2) returns a raw
# cross-encoder logit — NOT a calibrated probability. A sigmoid(logit) > 0.5
# cutoff is wrong: genuinely relevant chunks routinely score negative
# depending on query phrasing, so that cutoff silently drops correct answers.
#
# This model's logit scale is much more compressed than the old
# nv-rerank-qa-mistral-4b it replaced (that one spread roughly -22..+5, so its
# threshold was -6.0). Calibrated across a set of HR-policy-style queries
# against a labelled pool: genuinely relevant chunks — even loosely phrased —
# land at roughly -3 or above (observed min -2.8), while off-topic / wrong-KB
# chunks land at -5.3 or below (observed -5.3 to -8.2). -4.0 sits in that gap
# with margin on both sides.
#
# NOTE: calibrated on synthetic HR-style pairs, not the live KBs. Recalibrate
# against real queries/KBs if this lets too much or too little through, and
# re-check entirely if the reranker model changes — this number is specific to
# one model's score distribution, not a universal constant.
RERANK_SCORE_THRESHOLD = -4.0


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
        query_vecs: dict,
        top_k: int = PER_KB_TOP_K,
    ) -> list[RetrievedChunk]:
        collection = f"kb_{kb_id}"

        result = await self.qdrant.query_points(
            collection_name=collection,
            prefetch=[
                qmodels.Prefetch(
                    query=query_vecs["dense"].tolist(),
                    using="dense",
                    limit=top_k,
                ),
                qmodels.Prefetch(
                    query=qmodels.SparseVector(
                        indices=list(query_vecs["sparse"].keys()),
                        values=list(query_vecs["sparse"].values()),
                    ),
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
    embedder/reranker are the shared app-startup singletons. Embedding calls
    go through asyncio.to_thread since FlagEmbedding is not async-native
    (build-spec.md §9); reranking is a native async HTTP call (NVIDIA's
    hosted reranking NIM), so it's awaited directly."""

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
        query_vecs = await asyncio.to_thread(self.embedder.embed_query, query)

        tasks = [self.searcher.search(kb["id"], kb["name"], query_vecs) for kb in kbs]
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
        for chunk, logit in zip(pooled, scores):
            chunk.score = logit

        pooled.sort(key=lambda c: c.score, reverse=True)
        relevant = [c for c in pooled if c.score >= RERANK_SCORE_THRESHOLD]
        return relevant[:final_n]
