import uuid
from datetime import datetime

from pydantic import BaseModel, EmailStr


class AdminOrgCreateRequest(BaseModel):
    org_name: str
    admin_email: EmailStr
    admin_name: str | None = None


class AdminOrgListItem(BaseModel):
    id: uuid.UUID
    name: str
    created_at: datetime
    member_count: int


class AdminOrgCreateResponse(BaseModel):
    organization: AdminOrgListItem
    admin_email: str
    one_time_password: str
