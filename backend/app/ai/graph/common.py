from collections.abc import Sequence
from typing import Any

from langchain_core.messages import AnyMessage, BaseMessage, HumanMessage


def latest_user_text(state: dict[str, Any]) -> str:
    for message in reversed(state.get("messages", [])):
        if isinstance(message, HumanMessage):
            return str(message.content)
    return ""


def user_texts(messages: Sequence[AnyMessage]) -> list[str]:
    """Everything the user has typed in this conversation (grounding corpus)."""
    return [str(m.content) for m in messages if isinstance(m, HumanMessage)]


def history(state: dict[str, Any], window: int) -> list[BaseMessage]:
    """Recent turns before the current message, bounded to keep prompts small."""
    return list(state.get("messages", [])[:-1][-window:])
