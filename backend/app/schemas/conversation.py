import uuid
from datetime import datetime

from pydantic import BaseModel


class ConversationCreateRequest(BaseModel):
    kb_ids: list[uuid.UUID]
    title: str | None = None


class ConversationResponse(BaseModel):
    id: uuid.UUID
    org_id: uuid.UUID
    user_id: uuid.UUID
    title: str | None
    kb_ids: list[uuid.UUID]
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


class MessageResponse(BaseModel):
    id: uuid.UUID
    role: str
    content: str
    citations: list[dict] | None
    created_at: datetime

    model_config = {"from_attributes": True}


class ChatRequest(BaseModel):
    question: str
