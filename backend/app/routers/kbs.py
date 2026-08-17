import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import get_org_member, require_role
from app.core.qdrant import get_qdrant_client
from app.db.base import get_db
from app.db.models import Document, KnowledgeBase, OrgMember
from app.schemas.kb import KBCreateRequest, KBResponse
from app.services import storage
from app.services.ingestion import create_kb_collection, delete_kb_collection

router = APIRouter(prefix="/orgs/{org_id}/kbs", tags=["knowledge-bases"])


def _kb_response(kb: KnowledgeBase, document_count: int) -> KBResponse:
    return KBResponse(
        id=kb.id,
        org_id=kb.org_id,
        name=kb.name,
        description=kb.description,
        status=kb.status,
        created_at=kb.created_at,
        document_count=document_count,
    )


async def _count_documents(db: AsyncSession, kb_id: uuid.UUID) -> int:
    return await db.scalar(select(func.count()).select_from(Document).where(Document.kb_id == kb_id)) or 0


@router.post("", response_model=KBResponse, status_code=status.HTTP_201_CREATED)
async def create_kb(
    org_id: uuid.UUID,
    body: KBCreateRequest,
    _: OrgMember = Depends(require_role("org_admin")),
    db: AsyncSession = Depends(get_db),
):
    kb = KnowledgeBase(
        org_id=org_id,
        name=body.name,
        description=body.description,
        qdrant_collection="",
        status="active",
    )
    db.add(kb)
    await db.flush()

    kb.qdrant_collection = await create_kb_collection(get_qdrant_client(), kb.id)
    await db.commit()
    await db.refresh(kb)
    return _kb_response(kb, document_count=0)


@router.get("", response_model=list[KBResponse])
async def list_kbs(
    org_id: uuid.UUID,
    _: OrgMember = Depends(get_org_member),
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(
        select(KnowledgeBase, func.count(Document.id))
        .outerjoin(Document, Document.kb_id == KnowledgeBase.id)
        .where(KnowledgeBase.org_id == org_id)
        .group_by(KnowledgeBase.id)
    )
    return [_kb_response(kb, document_count=count) for kb, count in result.all()]


@router.get("/{kb_id}", response_model=KBResponse)
async def get_kb(
    org_id: uuid.UUID,
    kb_id: uuid.UUID,
    _: OrgMember = Depends(get_org_member),
    db: AsyncSession = Depends(get_db),
):
    kb = await db.get(KnowledgeBase, kb_id)
    if kb is None or kb.org_id != org_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Knowledge base not found")
    return _kb_response(kb, document_count=await _count_documents(db, kb_id))


@router.patch("/{kb_id}/archive", response_model=KBResponse)
async def archive_kb(
    org_id: uuid.UUID,
    kb_id: uuid.UUID,
    _: OrgMember = Depends(require_role("org_admin")),
    db: AsyncSession = Depends(get_db),
):
    kb = await db.get(KnowledgeBase, kb_id)
    if kb is None or kb.org_id != org_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Knowledge base not found")
    kb.status = "archived"
    await db.commit()
    await db.refresh(kb)
    return _kb_response(kb, document_count=await _count_documents(db, kb_id))


@router.delete("/{kb_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_kb(
    org_id: uuid.UUID,
    kb_id: uuid.UUID,
    _: OrgMember = Depends(require_role("org_admin")),
    db: AsyncSession = Depends(get_db),
):
    kb = await db.get(KnowledgeBase, kb_id)
    if kb is None or kb.org_id != org_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Knowledge base not found")

    result = await db.execute(select(Document).where(Document.kb_id == kb_id))
    for document in result.scalars().all():
        await storage.delete_document(document.file_path)

    await delete_kb_collection(get_qdrant_client(), kb_id)

    await db.execute(delete(Document).where(Document.kb_id == kb_id))
    await db.delete(kb)
    await db.commit()
