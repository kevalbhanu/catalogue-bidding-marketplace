import uuid
from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import (
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin, utcnow
from app.models.knowledge import KnowledgeAudience
from app.models.product import _enum


class MessageRole(StrEnum):
    USER = "USER"
    ASSISTANT = "ASSISTANT"
    SYSTEM = "SYSTEM"
    TOOL = "TOOL"


class ConversationThread(TimestampMixin, Base):
    """Short-term conversation context shared by both future agents. `id` is the
    LangGraph `thread_id`; `audience` says which assistant (buyer or seller) owns it."""

    __tablename__ = "conversation_threads"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    audience: Mapped[KnowledgeAudience] = mapped_column(
        _enum(KnowledgeAudience, "audience")
    )
    title: Mapped[str | None] = mapped_column(String(200))

    messages: Mapped[list["ConversationMessage"]] = relationship(
        back_populates="thread",
        order_by="ConversationMessage.seq",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )


class ConversationMessage(Base):
    __tablename__ = "conversation_messages"
    __table_args__ = (
        UniqueConstraint(
            "thread_id", "seq", name="uq_conversation_messages_thread_seq"
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    thread_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("conversation_threads.id", ondelete="CASCADE"), index=True
    )
    seq: Mapped[int] = mapped_column(Integer)  # position in the thread, starting at 1
    role: Mapped[MessageRole] = mapped_column(_enum(MessageRole, "role"))
    content: Mapped[str] = mapped_column(Text)
    extra: Mapped[dict[str, Any] | None] = mapped_column(JSONB)  # e.g. cited sources
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now()
    )

    thread: Mapped[ConversationThread] = relationship(back_populates="messages")


class UserAIPreference(TimestampMixin, Base):
    """Long-term preferences, deliberately separate from any one conversation. Phase 7
    decides what goes in; nothing here is derived from message history."""

    __tablename__ = "user_ai_preferences"

    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    preferences: Mapped[dict[str, Any]] = mapped_column(
        JSONB, default=dict, server_default="{}"
    )
