import uuid
from datetime import datetime

from pydantic import BaseModel


class DocumentResponse(BaseModel):
    id: uuid.UUID
    kb_id: uuid.UUID
    org_id: uuid.UUID
    title: str
    file_type: str
    status: str
    progress_message: str | None
    chunk_count: int | None
    created_at: datetime

    model_config = {"from_attributes": True}
