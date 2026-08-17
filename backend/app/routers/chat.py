import json
import logging
import uuid
from collections.abc import AsyncGenerator

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import get_org_member
from app.core.qdrant import get_qdrant_client
from app.db.base import async_session_factory, get_db
from app.db.models import Conversation, OrgMember
from app.schemas.conversation import ChatRequest
from app.services.chat_chain import GENERATION_FAILED_MESSAGE, MultiKBChatChain, stream_chat_and_persist
from app.services.model_singletons import ModelSingletons
from app.services.retriever import MultiKBRetriever

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/orgs/{org_id}/conversations/{conversation_id}", tags=["chat"])


@router.post("/chat")
async def chat(
    org_id: uuid.UUID,
    conversation_id: uuid.UUID,
    body: ChatRequest,
    request: Request,
    _: OrgMember = Depends(get_org_member),
    db: AsyncSession = Depends(get_db),
):
    conversation = await db.get(Conversation, conversation_id)
    if conversation is None or conversation.org_id != org_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Conversation not found")

    models: ModelSingletons = request.app.state.models

    async def event_stream() -> AsyncGenerator[str, None]:
        # Fresh session: StreamingResponse iterates this generator after the
        # request-scoped `db` dependency above has already been torn down.
        #
        # By the time we're here, the 200 + text/event-stream headers are
        # already committed — an uncaught exception can't turn into a 4xx/5xx
        # anymore, it just ends the stream. stream_chat_and_persist already
        # catches failures from generation itself and yields a clean
        # {"error": ...} event; this is the outer safety net for anything
        # else in this block (a missing `conv`, a DB failure on persist) so
        # the client is never left with a stream that just stops with no
        # explanation — the exact "I get nothing" failure mode this replaces.
        try:
            async with async_session_factory() as stream_db:
                conv = await stream_db.get(Conversation, conversation_id)
                if conv is None:
                    yield f"data: {json.dumps({'error': GENERATION_FAILED_MESSAGE})}\n\n"
                    return
                retriever = MultiKBRetriever(get_qdrant_client(), models.embedder, models.reranker)
                chain = MultiKBChatChain(retriever)
                async for event in stream_chat_and_persist(stream_db, chain, conv, body.question):
                    yield f"data: {json.dumps(event)}\n\n"
        except Exception:
            logger.exception("Unhandled error streaming chat for conversation %s", conversation_id)
            yield f"data: {json.dumps({'error': GENERATION_FAILED_MESSAGE})}\n\n"

    return StreamingResponse(event_stream(), media_type="text/event-stream")
