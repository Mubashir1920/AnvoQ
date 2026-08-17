import uuid
from datetime import datetime

from pydantic import BaseModel, field_validator


class KBCreateRequest(BaseModel):
    name: str
    description: str

    @field_validator("name", "description")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("This field is required and cannot be blank")
        return stripped


class KBResponse(BaseModel):
    id: uuid.UUID
    org_id: uuid.UUID
    name: str
    description: str | None
    status: str
    created_at: datetime
    document_count: int
