import asyncio
import uuid
from functools import lru_cache

from supabase import Client, create_client

from app.config import get_settings


@lru_cache
def get_storage_client() -> Client:
    settings = get_settings()
    return create_client(settings.supabase_url, settings.supabase_service_key)


def _bucket():
    return get_storage_client().storage.from_(get_settings().supabase_storage_bucket)


async def upload_document(org_id: uuid.UUID, kb_id: uuid.UUID, filename: str, content: bytes) -> str:
    """Uploads a document to Supabase Storage, returns the storage path
    (stored in documents.file_path per build-spec.md §4/§7)."""
    path = f"{org_id}/{kb_id}/{uuid.uuid4()}_{filename}"
    await asyncio.to_thread(_bucket().upload, path, content)
    return path


async def download_document(file_path: str) -> bytes:
    return await asyncio.to_thread(_bucket().download, file_path)


async def delete_document(file_path: str) -> None:
    await asyncio.to_thread(_bucket().remove, [file_path])
