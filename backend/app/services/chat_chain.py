"""
LangChain Orchestration Layer — adapted from the langchain_chat_chain.py
prototype. Wraps the framework-agnostic MultiKBRetriever into LangChain's
retriever interface, then: retrieve -> assemble prompt (grouped by KB) ->
Groq generate -> stream, plus persistence of conversation history and
query_logs (build-spec.md §5.3) that the prototype didn't own.
"""

import logging
import uuid
from collections.abc import AsyncGenerator, AsyncIterator
from datetime import datetime, timezone
from typing import Any

from langchain_core.callbacks import AsyncCallbackManagerForRetrieverRun
from langchain_core.documents import Document as LCDocument
from langchain_core.messages import AIMessage, HumanMessage
from langchain_core.retrievers import BaseRetriever
from langchain_groq import ChatGroq
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db.models import Conversation, KnowledgeBase, Message, QueryLog
from app.services.retriever import MultiKBRetriever, RetrievedChunk

logger = logging.getLogger(__name__)

GENERATION_FAILED_MESSAGE = "Something went wrong while generating the answer. Please try again."

SYSTEM_PROMPT = """You are an assistant answering questions using only the \
provided context from the organization's knowledge bases. Each context \
source below is numbered and labeled with the knowledge base and document \
it came from.

Rules:
- Only use information present in the context below.
- If the answer isn't in the context, say so plainly - do not guess.
- Cite every claim with the bracketed number of the source it came from, \
e.g. "The refund window is 30 days [1]." Place the marker right after the \
claim it supports, using the exact source numbers given below. Cite \
multiple sources as [1][2] if a claim draws on more than one.
- Be concise and direct.
- Use markdown to make multi-part answers readable: bullet/numbered lists \
for enumerable items, **bold** for key terms, short paragraphs for \
distinct sub-topics. Don't force structure onto a simple one-fact answer - \
plain prose is still right when there's nothing to enumerate."""


class LangChainMultiKBRetriever(BaseRetriever):
    """Thin adapter — keeps MultiKBRetriever framework-agnostic while still
    plugging into LangChain. Async-only: fan-out across KBs relies on
    asyncio.gather (build-spec.md §9)."""

    inner: MultiKBRetriever
    kbs: list[dict]

    class Config:
        arbitrary_types_allowed = True

    async def _aget_relevant_documents(
        self, query: str, *, run_manager: AsyncCallbackManagerForRetrieverRun
    ) -> list[LCDocument]:
        chunks = await self.inner.retrieve(query, kbs=self.kbs)
        return [self._to_document(c) for c in chunks]

    def _get_relevant_documents(self, query: str, *, run_manager) -> list[LCDocument]:
        raise NotImplementedError("Use the async path — retrieval fan-out is async.")

    @staticmethod
    def _to_document(chunk: RetrievedChunk) -> LCDocument:
        return LCDocument(
            page_content=chunk.text,
            metadata={
                "kb_id": chunk.kb_id,
                "kb_name": chunk.kb_name,
                "document_id": chunk.document_id,
                "document_title": chunk.document_title,
                "chunk_id": chunk.chunk_id,
                "score": chunk.score,
            },
        )


def format_context(documents: list[LCDocument]) -> str:
    """Numbers each source 1..N in the same order as `documents`, so the
    model's [n] markers line up exactly with the citations list built from
    that same order in stream_answer (grouped by KB in the label only, not
    in numbering, so numbering stays unambiguous)."""
    sections = []
    for i, doc in enumerate(documents, start=1):
        label = f"{doc.metadata['kb_name']} — {doc.metadata['document_title']}"
        sections.append(f"[{i}] ({label})\n{doc.page_content}")

    return "\n\n".join(sections)


def build_prompt(question: str, documents: list[LCDocument], history: list[dict]) -> list:
    messages: list[Any] = [("system", SYSTEM_PROMPT)]

    for turn in history:
        if turn["role"] == "user":
            messages.append(HumanMessage(content=turn["content"]))
        else:
            messages.append(AIMessage(content=turn["content"]))

    context = format_context(documents)
    user_turn = f"Context:\n{context}\n\nQuestion: {question}"
    messages.append(HumanMessage(content=user_turn))

    return messages


class MultiKBChatChain:
    def __init__(self, inner_retriever: MultiKBRetriever, model: str | None = None):
        self.inner_retriever = inner_retriever
        settings = get_settings()
        self.llm = ChatGroq(
            model=model or settings.groq_model, api_key=settings.groq_api_key, streaming=True
        )

    async def stream_answer(
        self, question: str, kbs: list[dict], history: list[dict]
    ) -> AsyncIterator[dict]:
        """Yields {"token": ...} repeated, then a final {"citations": [...]}
        — same SSE protocol as the prior single-KB project (build-spec.md §5.3)."""
        retriever = LangChainMultiKBRetriever(inner=self.inner_retriever, kbs=kbs)
        documents = await retriever._aget_relevant_documents(question, run_manager=None)

        if not documents:
            yield {"token": "I couldn't find anything relevant in the selected knowledge bases."}
            yield {"citations": []}
            return

        messages = build_prompt(question, documents, history)

        async for chunk in self.llm.astream(messages):
            if chunk.content:
                yield {"token": chunk.content}

        citations = [
            {
                "n": i,
                "kb_id": d.metadata["kb_id"],
                "kb_name": d.metadata["kb_name"],
                "document_id": d.metadata["document_id"],
                "document_title": d.metadata["document_title"],
                "excerpt": d.page_content[:200],
            }
            for i, d in enumerate(documents, start=1)
        ]
        yield {"citations": citations}


async def _load_history(db: AsyncSession, conversation_id: uuid.UUID) -> list[dict]:
    result = await db.execute(
        select(Message).where(Message.conversation_id == conversation_id).order_by(Message.created_at)
    )
    return [{"role": m.role, "content": m.content} for m in result.scalars().all()]


async def _load_kbs(db: AsyncSession, kb_ids: list[uuid.UUID]) -> list[dict]:
    result = await db.execute(select(KnowledgeBase).where(KnowledgeBase.id.in_(kb_ids)))
    return [{"id": str(kb.id), "name": kb.name} for kb in result.scalars().all()]


def _derive_title(question: str, max_len: int = 60) -> str:
    """Conversation title from the opening of the first question asked in it."""
    q = " ".join(question.strip().split())
    if len(q) <= max_len:
        return q
    return q[:max_len].rsplit(" ", 1)[0] + "…"


async def stream_chat_and_persist(
    db: AsyncSession,
    chain: MultiKBChatChain,
    conversation: Conversation,
    question: str,
) -> AsyncGenerator[dict, None]:
    """DB-aware wrapper around MultiKBChatChain.stream_answer: loads history
    from Postgres, streams the answer, then persists the user/assistant
    messages (with citations) and a query_logs row (build-spec.md §5.3).

    A failure partway through generation (Groq/Qdrant/reranker error, etc.)
    used to propagate straight out of this generator — the SSE response had
    already committed its 200 with no way to change status, so the stream
    just ended with no data and no persistence, and the client saw nothing at
    all. Now that path is caught here: whatever was already generated is
    still persisted (so a reload doesn't lose an answer the user already saw
    stream in), and an explicit {"error": ...} event is yielded so the
    client always has something to show instead of a silent empty turn."""
    history = await _load_history(db, conversation.id)
    kbs = await _load_kbs(db, conversation.kb_ids)

    answer_parts: list[str] = []
    citations: list[dict] = []

    try:
        async for event in chain.stream_answer(question, kbs, history):
            if "token" in event:
                answer_parts.append(event["token"])
            if "citations" in event:
                citations = event["citations"]
            yield event
    except Exception:
        logger.exception("Chat generation failed for conversation %s", conversation.id)
        yield {"error": GENERATION_FAILED_MESSAGE}

    if not answer_parts:
        # Failed before producing a single token — nothing to persist. (The
        # "no relevant chunks" case isn't this path: it yields its own
        # explanatory token, so answer_parts is non-empty there.)
        return

    db.add(Message(conversation_id=conversation.id, role="user", content=question))
    db.add(
        Message(
            conversation_id=conversation.id,
            role="assistant",
            content="".join(answer_parts),
            citations=citations,
        )
    )
    db.add(
        QueryLog(
            org_id=conversation.org_id,
            user_id=conversation.user_id,
            kb_ids=conversation.kb_ids,
            question=question,
        )
    )
    if not conversation.title:
        conversation.title = _derive_title(question)
    conversation.updated_at = datetime.now(timezone.utc)
    await db.commit()
