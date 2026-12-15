import uuid

from fastapi import APIRouter, Depends, HTTPException, UploadFile, status
from fastapi.responses import Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import get_org_member, require_role
from app.core.qdrant import get_qdrant_client
from app.core.state import get_embedder
from app.db.base import get_db
from app.db.models import Document, KnowledgeBase, OrgMember
from app.schemas.document import DocumentResponse
from app.services import storage
from app.services.ingestion import delete_document_points, run_ingestion
from app.services.model_singletons import EmbeddingService

router = APIRouter(prefix="/orgs/{org_id}/kbs/{kb_id}/documents", tags=["documents"])


async def _get_kb_or_404(org_id: uuid.UUID, kb_id: uuid.UUID, db: AsyncSession) -> KnowledgeBase:
    kb = await db.get(KnowledgeBase, kb_id)
    if kb is None or kb.org_id != org_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Knowledge base not found")
    return kb


@router.post("", response_model=DocumentResponse, status_code=status.HTTP_201_CREATED)
async def upload_document(
    org_id: uuid.UUID,
    kb_id: uuid.UUID,
    file: UploadFile,
    _: OrgMember = Depends(require_role("org_admin")),
    db: AsyncSession = Depends(get_db),
    embedder: EmbeddingService = Depends(get_embedder),
):
    if not file.filename or not file.filename.lower().endswith(".pdf"):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Only PDF uploads are supported for MVP",
        )

    await _get_kb_or_404(org_id, kb_id, db)

    content = await file.read()
    file_path = await storage.upload_document(org_id, kb_id, file.filename, content)

    document = Document(
        kb_id=kb_id,
        org_id=org_id,
        title=file.filename,
        file_path=file_path,
        file_type="pdf",
        status="pending",
    )
    db.add(document)
    await db.commit()
    await db.refresh(document)

    # Ingested inline rather than as a BackgroundTask: on Vercel's serverless
    # runtime, work scheduled after the response is sent isn't guaranteed to
    # run to completion. The request now returns once the document is
    # ready (or errored) — run_ingestion records failures on the row itself
    # rather than raising.
    await run_ingestion(
        qdrant=get_qdrant_client(),
        embedder=embedder,
        document_id=document.id,
        org_id=org_id,
        kb_id=kb_id,
        document_title=document.title,
        file_path=document.file_path,
        file_type=document.file_type,
    )
    # run_ingestion updated the row through its own session — reload it so the
    # response carries the final status/chunk_count.
    await db.refresh(document)

    return document


@router.get("", response_model=list[DocumentResponse])
async def list_documents(
    org_id: uuid.UUID,
    kb_id: uuid.UUID,
    _: OrgMember = Depends(get_org_member),
    db: AsyncSession = Depends(get_db),
):
    await _get_kb_or_404(org_id, kb_id, db)
    result = await db.execute(select(Document).where(Document.kb_id == kb_id))
    return result.scalars().all()


async def _get_document_or_404(
    org_id: uuid.UUID, kb_id: uuid.UUID, document_id: uuid.UUID, db: AsyncSession
) -> Document:
    document = await db.get(Document, document_id)
    if document is None or document.kb_id != kb_id or document.org_id != org_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found")
    return document


@router.get("/{document_id}", response_model=DocumentResponse)
async def get_document(
    org_id: uuid.UUID,
    kb_id: uuid.UUID,
    document_id: uuid.UUID,
    _: OrgMember = Depends(get_org_member),
    db: AsyncSession = Depends(get_db),
):
    return await _get_document_or_404(org_id, kb_id, document_id, db)


@router.get("/{document_id}/download")
async def download_document(
    org_id: uuid.UUID,
    kb_id: uuid.UUID,
    document_id: uuid.UUID,
    _: OrgMember = Depends(get_org_member),
    db: AsyncSession = Depends(get_db),
):
    document = await _get_document_or_404(org_id, kb_id, document_id, db)
    content = await storage.download_document(document.file_path)
    return Response(
        content=content,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{document.title}"'},
    )


@router.delete("/{document_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_document(
    org_id: uuid.UUID,
    kb_id: uuid.UUID,
    document_id: uuid.UUID,
    _: OrgMember = Depends(require_role("org_admin")),
    db: AsyncSession = Depends(get_db),
):
    document = await _get_document_or_404(org_id, kb_id, document_id, db)
    await delete_document_points(get_qdrant_client(), kb_id, document_id)
    await storage.delete_document(document.file_path)
    await db.delete(document)
    await db.commit()
