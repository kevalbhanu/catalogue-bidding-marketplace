"""Shared graph state for both agents.

`messages` is the conversation (LangGraph's `add_messages` reducer appends instead of
overwriting) and is the part that persists across turns. Other keys are either per-turn
scratch space, reset by the `start_turn` node, or small carried facts (`last_products`,
`draft`) that let follow-up messages refer to earlier answers. Values are plain JSON
types so the checkpointer can store them without custom serializers.
"""

from typing import Annotated, Any, TypedDict

from langchain_core.messages import AnyMessage
from langgraph.graph.message import add_messages


class SearchState(TypedDict, total=False):
    messages: Annotated[list[AnyMessage], add_messages]
    plan: dict[str, Any] | None  # the model's reading of the request
    products: list[dict[str, Any]]  # catalogue results for this turn
    knowledge: list[dict[str, Any]]  # retrieved buyer-knowledge chunks for this turn
    notes: list[str]  # tool failures and corrections, returned as warnings
    reply: dict[str, Any] | None  # final answer of this turn
    last_products: list[dict[str, str]]  # carried: products shown last, for follow-ups


class ListingState(TypedDict, total=False):
    messages: Annotated[list[AnyMessage], add_messages]
    extraction: dict[str, Any] | None
    draft: dict[str, Any]  # carried: the listing draft built up over the conversation
    knowledge: list[dict[str, Any]]  # retrieved seller guidelines for this turn
    answer: dict[str, Any] | None  # grounded answer to a guidelines question
    missing: list[str]
    errors: list[str]
    notes: list[str]
    reply: dict[str, Any] | None
