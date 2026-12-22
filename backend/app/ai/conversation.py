"""Shared conversation state for the buyer and seller assistants (used in Phase 7).

`ConversationState` is a LangGraph state schema: `messages` uses the `add_messages`
reducer, so a graph built on it appends instead of overwriting, and `thread_id` is the
value LangGraph's `configurable.thread_id` expects. Persistence here is our own
PostgreSQL tables (conversation_threads / conversation_messages), which also give
ownership checks and a stable audit trail. Wiring a LangGraph checkpointer on top is a
Phase 7 decision (see docs); nothing in this schema has to change for it.

Short-term context (this thread's messages) and long-term preferences
(`user_ai_preferences`) are separate on purpose.
"""

from typing import Annotated, Any, TypedDict

from langchain_core.messages import (
    AIMessage,
    AnyMessage,
    BaseMessage,
    HumanMessage,
    SystemMessage,
    ToolMessage,
)
from langgraph.graph.message import add_messages

from app.models import MessageRole


class ConversationState(TypedDict, total=False):
    thread_id: str
    audience: str  # BUYER or SELLER: which knowledge and assistant this thread uses
    messages: Annotated[list[AnyMessage], add_messages]
    sources: list[dict[str, Any]]  # citations from the latest retrieval
    preferences: dict[str, Any]  # long-term preferences, loaded read-only per turn


def to_langchain(
    role: MessageRole, content: str, extra: dict[str, Any] | None = None
) -> BaseMessage:
    extra = extra or {}
    match role:
        case MessageRole.USER:
            return HumanMessage(content=content)
        case MessageRole.ASSISTANT:
            return AIMessage(content=content, additional_kwargs=extra)
        case MessageRole.SYSTEM:
            return SystemMessage(content=content)
        case _:
            return ToolMessage(
                content=content, tool_call_id=str(extra.get("tool_call_id", "tool"))
            )


def role_of(message: BaseMessage) -> MessageRole:
    if isinstance(message, HumanMessage):
        return MessageRole.USER
    if isinstance(message, AIMessage):
        return MessageRole.ASSISTANT
    if isinstance(message, SystemMessage):
        return MessageRole.SYSTEM
    return MessageRole.TOOL
