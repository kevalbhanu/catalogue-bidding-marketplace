import uuid

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import (
    ConversationMessage,
    ConversationThread,
    KnowledgeAudience,
    UserAIPreference,
)

# Repository methods never commit; the service layer owns the transaction.


async def get_thread(
    session: AsyncSession,
    thread_id: uuid.UUID,
    user_id: uuid.UUID,
    *,
    for_update: bool = False,
) -> ConversationThread | None:
    """Only the owner's thread: someone else's id looks like a missing one."""
    statement = select(ConversationThread).where(
        ConversationThread.id == thread_id, ConversationThread.user_id == user_id
    )
    if for_update:
        statement = statement.with_for_update()
    return await session.scalar(statement.execution_options(populate_existing=True))


async def next_seq(session: AsyncSession, thread_id: uuid.UUID) -> int:
    last = await session.scalar(
        select(func.max(ConversationMessage.seq)).where(
            ConversationMessage.thread_id == thread_id
        )
    )
    return (last or 0) + 1


async def recent_messages(
    session: AsyncSession, thread_id: uuid.UUID, limit: int
) -> list[ConversationMessage]:
    rows = await session.scalars(
        select(ConversationMessage)
        .where(ConversationMessage.thread_id == thread_id)
        .order_by(ConversationMessage.seq.desc())
        .limit(limit)
    )
    return list(reversed(list(rows)))


async def get_preferences(
    session: AsyncSession, user_id: uuid.UUID
) -> UserAIPreference | None:
    return await session.get(UserAIPreference, user_id, populate_existing=True)


async def lock_thread_for_run(
    session: AsyncSession, thread_id: uuid.UUID, user_id: uuid.UUID
) -> ConversationThread | None:
    """Owner's thread, locked against concurrent agent runs until the transaction ends.

    FOR NO KEY UPDATE (not FOR UPDATE) so the checkpoint writes, which take a FOR KEY
    SHARE lock on this row through their foreign key from other connections, are not
    blocked by the run that is producing them.
    """
    return await session.scalar(
        select(ConversationThread)
        .where(
            ConversationThread.id == thread_id, ConversationThread.user_id == user_id
        )
        .with_for_update(key_share=True)
        .execution_options(populate_existing=True)
    )


async def list_threads(
    session: AsyncSession, user_id: uuid.UUID, audience: KnowledgeAudience, limit: int
) -> list[ConversationThread]:
    rows = await session.scalars(
        select(ConversationThread)
        .where(
            ConversationThread.user_id == user_id,
            ConversationThread.audience == audience,
        )
        .order_by(ConversationThread.updated_at.desc(), ConversationThread.id)
        .limit(limit)
    )
    return list(rows)


async def count_messages(session: AsyncSession, thread_id: uuid.UUID) -> int:
    return (
        await session.scalar(
            select(func.count(ConversationMessage.id)).where(
                ConversationMessage.thread_id == thread_id
            )
        )
        or 0
    )
