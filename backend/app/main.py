import logging
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from slowapi import _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded
from slowapi.middleware import SlowAPIMiddleware

from app.config import get_settings
from app.core.limiter import limiter
from app.routers import admin, auth, chat, conversations, documents, kbs, orgs
from app.services.model_singletons import ModelSingletons

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    # One HTTP client shared for the process lifetime, for connection pooling
    # against both hosted model APIs (OpenRouter embeddings, NVIDIA reranking
    # NIM). No model weights are loaded in-process.
    settings = get_settings()
    http_client = httpx.AsyncClient(timeout=30.0)
    app.state.models = ModelSingletons(
        http_client,
        openrouter_api_key=settings.openrouter_api_key,
        openrouter_embed_model=settings.openrouter_embed_model,
        nvidia_api_key=settings.nvidia_api_key,
        nvidia_rerank_model=settings.nvidia_rerank_model,
    )
    yield
    await http_client.aclose()


app = FastAPI(title="Multi-Tenant RAG Platform", lifespan=lifespan)

app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)
app.add_middleware(SlowAPIMiddleware)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:3000",
        "http://localhost:3001",
        "https://anvoq.vercel.app",
    ],
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(auth.router)
app.include_router(admin.router)
app.include_router(orgs.router)
app.include_router(kbs.router)
app.include_router(documents.router)
app.include_router(conversations.router)
app.include_router(chat.router)


# Catch-all for anything that isn't already an intentional HTTPException
# (SQLAlchemy/httpx/Qdrant errors, bugs, etc.) — FastAPI still routes
# HTTPException to its own default handler first since that's a more specific
# match, so existing 401/403/404s elsewhere are unaffected. Without this,
# an uncaught exception's raw message (which can contain internal details —
# a query fragment, a stack frame, a connection string) reaches the client;
# with it, the client always gets the same safe, generic body, and the real
# detail goes to the server log instead.
@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    logger.exception("Unhandled error on %s %s", request.method, request.url.path)
    return JSONResponse(status_code=500, content={"detail": "Something went wrong. Please try again."})


@app.get("/health")
async def health():
    return {"status": "ok"}
