import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import get_current_user, get_org_member
from app.db.base import get_db
from app.db.models import Conversation, KnowledgeBase, Message, OrgMember, User
from app.schemas.conversation import ConversationCreateRequest, ConversationResponse, MessageResponse

router = APIRouter(prefix="/orgs/{org_id}/conversations", tags=["conversations"])


@router.post("", response_model=ConversationResponse, status_code=status.HTTP_201_CREATED)
async def create_conversation(
    org_id: uuid.UUID,
    body: ConversationCreateRequest,
    _: OrgMember = Depends(get_org_member),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    if not body.kb_ids:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="kb_ids must not be empty")

    result = await db.execute(
        select(KnowledgeBase).where(KnowledgeBase.id.in_(body.kb_ids), KnowledgeBase.org_id == org_id)
    )
    found = result.scalars().all()
    if len(found) != len(set(body.kb_ids)):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="One or more knowledge bases not found in this org"
        )

    conversation = Conversation(
        org_id=org_id, user_id=current_user.id, title=body.title, kb_ids=body.kb_ids
    )
    db.add(conversation)
    await db.commit()
    await db.refresh(conversation)
    return conversation


@router.get("", response_model=list[ConversationResponse])
async def list_conversations(
    org_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    _: OrgMember = Depends(get_org_member),
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(
        select(Conversation)
        .where(Conversation.org_id == org_id, Conversation.user_id == current_user.id)
        .order_by(Conversation.updated_at.desc())
    )
    return result.scalars().all()


async def _get_conversation_or_404(org_id: uuid.UUID, conversation_id: uuid.UUID, db: AsyncSession) -> Conversation:
    conversation = await db.get(Conversation, conversation_id)
    if conversation is None or conversation.org_id != org_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Conversation not found")
    return conversation


@router.get("/{conversation_id}", response_model=ConversationResponse)
async def get_conversation(
    org_id: uuid.UUID,
    conversation_id: uuid.UUID,
    _: OrgMember = Depends(get_org_member),
    db: AsyncSession = Depends(get_db),
):
    return await _get_conversation_or_404(org_id, conversation_id, db)


@router.get("/{conversation_id}/messages", response_model=list[MessageResponse])
async def list_messages(
    org_id: uuid.UUID,
    conversation_id: uuid.UUID,
    _: OrgMember = Depends(get_org_member),
    db: AsyncSession = Depends(get_db),
):
    await _get_conversation_or_404(org_id, conversation_id, db)
    result = await db.execute(
        select(Message).where(Message.conversation_id == conversation_id).order_by(Message.created_at)
    )
    return result.scalars().all()


@router.delete("/{conversation_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_conversation(
    org_id: uuid.UUID,
    conversation_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    _: OrgMember = Depends(get_org_member),
    db: AsyncSession = Depends(get_db),
):
    conversation = await _get_conversation_or_404(org_id, conversation_id, db)
    if conversation.user_id != current_user.id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="You can only delete your own conversations")

    await db.execute(delete(Message).where(Message.conversation_id == conversation_id))
    await db.delete(conversation)
    await db.commit()
