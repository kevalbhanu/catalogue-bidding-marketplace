import uuid

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import ConversationMessage, ConversationThread, UserAIPreference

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
