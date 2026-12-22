"""Knowledge tool: audience-scoped retrieval over the Phase 6 RAG store.

The audience is fixed by the agent that owns the tool, never chosen by the model, so a
buyer agent cannot read seller knowledge or the reverse.
"""

from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.providers.base import EmbeddingProvider
from app.ai.schemas.rag import RetrievedChunk
from app.core.config import Settings
from app.models import KnowledgeAudience
from app.services import knowledge_service


async def retrieve_knowledge(
    session: AsyncSession,
    embedder: EmbeddingProvider,
    settings: Settings,
    audience: KnowledgeAudience,
    query: str,
) -> list[RetrievedChunk]:
    return await knowledge_service.retrieve(
        session, embedder, settings, query=query, audience=audience
    )
