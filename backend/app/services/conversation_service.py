"""Conversation threads and long-term preferences, shared by both assistants."""

import uuid
from typing import Any

from langchain_core.messages import BaseMessage
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.conversation import ConversationState, role_of, to_langchain
from app.core.errors import DomainValidationError, NotFoundError
from app.models import (
    ConversationMessage,
    ConversationThread,
    KnowledgeAudience,
    MessageRole,
    User,
    UserAIPreference,
)
from app.repositories import conversation_repository as repo

MAX_MESSAGE_CHARS = 8000
DEFAULT_WINDOW = 20  # messages handed to the model: bounded context, bounded cost


async def create_thread(
    session: AsyncSession,
    user: User,
    audience: KnowledgeAudience,
    title: str | None = None,
) -> ConversationThread:
    thread = ConversationThread(user_id=user.id, audience=audience, title=title)
    session.add(thread)
    await session.commit()
    return thread


async def get_thread(
    session: AsyncSession, user: User, thread_id: uuid.UUID
) -> ConversationThread:
    thread = await repo.get_thread(session, thread_id, user.id)
    if thread is None:
        raise NotFoundError("Conversation not found")
    return thread


async def append_message(
    session: AsyncSession,
    user: User,
    thread_id: uuid.UUID,
    role: MessageRole,
    content: str,
    extra: dict[str, Any] | None = None,
) -> ConversationMessage:
    if not content.strip() or len(content) > MAX_MESSAGE_CHARS:
        raise DomainValidationError(
            f"A message must be 1 to {MAX_MESSAGE_CHARS} characters long"
        )
    # The thread row lock serialises writers, so `seq` stays gap-free and unique.
    thread = await repo.get_thread(session, thread_id, user.id, for_update=True)
    if thread is None:
        raise NotFoundError("Conversation not found")
    message = ConversationMessage(
        thread_id=thread.id,
        seq=await repo.next_seq(session, thread.id),
        role=role,
        content=content,
        extra=extra,
    )
    session.add(message)
    thread.title = thread.title or (content[:80] if role is MessageRole.USER else None)
    await session.commit()
    return message


async def load_state(
    session: AsyncSession,
    user: User,
    thread_id: uuid.UUID,
    window: int = DEFAULT_WINDOW,
) -> ConversationState:
    """The thread as a LangGraph-compatible state: recent messages plus preferences."""
    thread = await get_thread(session, user, thread_id)
    rows = await repo.recent_messages(session, thread.id, window)
    messages: list[BaseMessage] = [
        to_langchain(r.role, r.content, r.extra) for r in rows
    ]
    stored = await repo.get_preferences(session, user.id)
    last_sources = next(
        ((r.extra or {}).get("sources", []) for r in reversed(rows) if r.extra), []
    )
    return ConversationState(
        thread_id=str(thread.id),
        audience=thread.audience.value,
        messages=messages,
        sources=last_sources,
        preferences=dict(stored.preferences) if stored else {},
    )


async def save_messages(
    session: AsyncSession, user: User, thread_id: uuid.UUID, messages: list[BaseMessage]
) -> None:
    """Persist messages produced by a graph run (role mapped back from the message type)."""
    for message in messages:
        await append_message(
            session, user, thread_id, role_of(message), str(message.content)
        )


async def set_preferences(
    session: AsyncSession, user: User, preferences: dict[str, Any]
) -> UserAIPreference:
    row = await repo.get_preferences(session, user.id)
    if row is None:
        row = UserAIPreference(user_id=user.id, preferences=preferences)
        session.add(row)
    else:
        row.preferences = preferences
    await session.commit()
    return row
