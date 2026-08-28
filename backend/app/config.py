from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str
    db_pool_size: int = 5
    db_max_overflow: int = 5
    db_pool_recycle_seconds: int = 1800

    supabase_url: str
    supabase_service_key: str
    supabase_storage_bucket: str = "documents"

    qdrant_url: str
    qdrant_api_key: str

    groq_api_key: str
    # llama-3.3-70b-versatile was shut down by Groq on 2026-08-16; gpt-oss-120b
    # is Groq's recommended replacement across nearly all their 2026
    # deprecations (see console.groq.com/docs/deprecations) — 131k context,
    # clean (non-leaking) output unlike qwen3.6-27b, which streams its
    # <think> reasoning straight into content.
    groq_model: str = "openai/gpt-oss-120b"

    nvidia_api_key: str
    # nv-rerank-qa-mistral-4b was deprecated/removed by NVIDIA on 2026-08-24;
    # llama-nemotron-rerank-vl-1b-v2 is the current hosted reranking NIM. The
    # "nvidia/" prefix is required — the bare name 404s ("Unknown model").
    nvidia_rerank_model: str = "nvidia/llama-nemotron-rerank-vl-1b-v2"

    session_expire_minutes: int = 1440

    # Path to tesseract.exe — only needed if it's not already on PATH (the
    # common case on Windows, where the installer doesn't add it by default).
    tesseract_cmd: str | None = None


@lru_cache
def get_settings() -> Settings:
    return Settings()
