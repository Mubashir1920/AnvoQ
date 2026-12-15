"""Rebuilds every KB's Qdrant collection and re-ingests all its documents.

Needed whenever the embedding setup changes in a way that makes existing
vectors incompatible — e.g. the move from local BGE-M3 (1024-dim dense +
BGE-M3 lexical sparse) to OpenRouter dense + Qdrant-side BM25 sparse. Old and
new vectors can't be mixed in one collection, so each collection is dropped,
recreated with the current schema, and every document is re-run through the
normal ingestion pipeline from its original file in Supabase Storage.

Destructive: search over a KB returns nothing until its documents finish
re-ingesting. Run with --dry-run first to see what will be touched.

Usage (from backend/, with .venv active):
    python -m scripts.reindex_all --dry-run
    python -m scripts.reindex_all --yes
    python -m scripts.reindex_all --yes --kb <kb-uuid>   # just one KB
"""

import argparse
import asyncio
import uuid

import httpx
from sqlalchemy import select

from app.config import get_settings
from app.core.qdrant import get_qdrant_client
from app.db.base import async_session_factory
from app.db.models import Document, KnowledgeBase
from app.services.ingestion import create_kb_collection, run_ingestion
from app.services.model_singletons import EmbeddingService


async def reindex(dry_run: bool, kb_filter: uuid.UUID | None) -> None:
    settings = get_settings()
    qdrant = get_qdrant_client()

    async with async_session_factory() as db:
        query = select(KnowledgeBase).order_by(KnowledgeBase.created_at)
        if kb_filter is not None:
            query = query.where(KnowledgeBase.id == kb_filter)
        kbs = (await db.execute(query)).scalars().all()

        plan: list[tuple[KnowledgeBase, list[Document]]] = []
        for kb in kbs:
            docs = (
                await db.execute(
                    select(Document).where(Document.kb_id == kb.id).order_by(Document.created_at)
                )
            ).scalars().all()
            plan.append((kb, list(docs)))

    if not plan:
        print("No knowledge bases found.")
        return

    total_docs = sum(len(docs) for _, docs in plan)
    print(f"{len(plan)} knowledge base(s), {total_docs} document(s):")
    for kb, docs in plan:
        print(f"  kb_{kb.id}  {kb.name!r} ({kb.status}) — {len(docs)} document(s)")
    if dry_run:
        print("Dry run: nothing changed.")
        return

    failed: list[tuple[str, str]] = []
    async with httpx.AsyncClient(timeout=30.0) as http_client:
        embedder = EmbeddingService(http_client, settings.openrouter_api_key, settings.openrouter_embed_model)

        for kb, docs in plan:
            collection = f"kb_{kb.id}"
            print(f"\n== {kb.name!r} ({collection})")
            if await qdrant.collection_exists(collection):
                await qdrant.delete_collection(collection)
            await create_kb_collection(qdrant, kb.id)
            print("   collection recreated")

            # Sequential on purpose: the free OpenRouter tier is rate-limited
            # per minute, and EmbeddingService already retries 429s.
            for i, doc in enumerate(docs, 1):
                await run_ingestion(
                    qdrant=qdrant,
                    embedder=embedder,
                    document_id=doc.id,
                    org_id=doc.org_id,
                    kb_id=kb.id,
                    document_title=doc.title,
                    file_path=doc.file_path,
                    file_type=doc.file_type,
                )
                # run_ingestion records the outcome on the row instead of raising.
                async with async_session_factory() as db:
                    refreshed = await db.get(Document, doc.id)
                status = refreshed.status if refreshed else "missing"
                detail = f"{refreshed.chunk_count} chunks" if status == "ready" else (
                    refreshed.progress_message if refreshed else "row deleted"
                )
                print(f"   [{i}/{len(docs)}] {status:7} {doc.title} — {detail}")
                if status != "ready":
                    failed.append((doc.title, str(detail)))

    print(f"\nDone. {total_docs - len(failed)}/{total_docs} document(s) re-ingested.")
    if failed:
        print("Failed:")
        for title, detail in failed:
            print(f"  {title}: {detail}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Recreate all KB Qdrant collections and re-ingest every document.")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--dry-run", action="store_true", help="List what would be reindexed, change nothing.")
    mode.add_argument("--yes", action="store_true", help="Actually drop and rebuild the collections.")
    parser.add_argument("--kb", type=uuid.UUID, default=None, help="Only reindex this KB id.")
    args = parser.parse_args()

    asyncio.run(reindex(dry_run=args.dry_run, kb_filter=args.kb))


if __name__ == "__main__":
    main()
