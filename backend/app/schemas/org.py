import uuid
from datetime import datetime

from pydantic import BaseModel, EmailStr


class OrgResponse(BaseModel):
    id: uuid.UUID
    name: str
    created_at: datetime

    model_config = {"from_attributes": True}


class MemberInviteRequest(BaseModel):
    email: EmailStr
    name: str | None = None


class MemberResponse(BaseModel):
    id: uuid.UUID
    user_id: uuid.UUID
    email: str
    name: str | None
    role: str
    created_at: datetime


class MemberInviteResponse(MemberResponse):
    one_time_password: str
