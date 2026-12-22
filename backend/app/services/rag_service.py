"""Grounded question answering: retrieve, build a safe prompt, validate the answer."""

import logging
import time

from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.prompts import GROUNDED_PROMPT, render_context
from app.ai.providers.base import ChatProvider, EmbeddingProvider
from app.ai.safety import neutralise, scan_for_injection, validate_query
from app.ai.schemas.rag import GroundedAnswer, RetrievedChunk
from app.ai.validation import validate_grounded_answer
from app.core.config import Settings
from app.models import KnowledgeAudience, KnowledgeDocType
from app.schemas.knowledge import AnswerCitationOut, AnswerResponse
from app.services import knowledge_service

logger = logging.getLogger("app.ai")

NO_CONTEXT_ANSWER = "I could not find this in the available knowledge documents."


async def answer_question(
    session: AsyncSession,
    chat: ChatProvider,
    embedder: EmbeddingProvider,
    settings: Settings,
    *,
    question: str,
    audience: KnowledgeAudience,
    category: str | None = None,
    doc_type: KnowledgeDocType | None = None,
    top_k: int | None = None,
) -> AnswerResponse:
    question = validate_query(question, settings.ai_max_query_chars)
    retrieved = await knowledge_service.retrieve(
        session,
        embedder,
        settings,
        query=question,
        audience=audience,
        top_k=top_k,
        category=category,
        doc_type=doc_type,
    )
    if not retrieved:  # nothing relevant: no model call, no tokens, no invented answer
        return AnswerResponse(
            answer=NO_CONTEXT_ANSWER,
            insufficient_context=True,
            citations=[],
            sources_considered=0,
        )
    context, used = render_context(retrieved, settings.ai_max_context_chars)
    # Validation (above) bounds the question; neutralising only protects the prompt layout.
    messages = GROUNDED_PROMPT.format_messages(
        context=context, question=neutralise(question)
    )
    started = time.perf_counter()
    result = await chat.generate_structured(messages, GroundedAnswer)
    result = validate_grounded_answer(result, used)
    logger.info(
        "rag answer audience=%s chunks=%d cited=%d insufficient=%s ms=%d",
        audience.value,
        len(used),
        len(result.citations),
        result.insufficient_context,
        int((time.perf_counter() - started) * 1000),
    )
    by_id: dict[str, RetrievedChunk] = {str(c.chunk_id): c for c in used}
    warnings = sorted({w for c in used for w in scan_for_injection(c.content)})
    return AnswerResponse(
        answer=result.answer,
        insufficient_context=result.insufficient_context,
        citations=[
            AnswerCitationOut(
                chunk_id=c.chunk_id,
                source=by_id[c.chunk_id].source,
                title=by_id[c.chunk_id].title,
                quote=c.quote,
            )
            for c in result.citations
        ],
        sources_considered=len(used),
        warnings=[
            f"Retrieved text matched a prompt-injection pattern: {w}" for w in warnings
        ],
    )
