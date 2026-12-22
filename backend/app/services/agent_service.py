"""Running the agents for an authenticated user.

This layer, not the graph and not the checkpointer, decides who may touch a conversation:
every request resolves the thread through the caller's own id first (someone else's
thread looks like a missing one), and a thread only ever runs the agent of its own
audience. It then locks the thread so two requests cannot interleave on one
conversation, runs the graph, and records the exchange. A failed run is rolled back to
the thread's previous checkpoint so a retry does not see the failed message twice.
"""

import logging
import uuid
from typing import Any

from langchain_core.messages import HumanMessage
from langgraph.errors import GraphRecursionError
from sqlalchemy import delete, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.agents.listing import ListingDeps, build_listing_graph
from app.ai.agents.search import SearchDeps, build_search_graph
from app.ai.errors import AIResponseError
from app.ai.graph.checkpointer import PostgresCheckpointSaver
from app.ai.providers.base import ChatProvider, EmbeddingProvider
from app.ai.safety import validate_query
from app.ai.schemas.agents import (
    ListingAgentResponse,
    ListingChatRequest,
    ListingDraft,
    ProductCard,
    SearchAgentResponse,
    SourceOut,
    ThreadDetail,
)
from app.core.config import Settings
from app.core.errors import ConflictError, NotFoundError
from app.models import (
    ConversationMessage,
    ConversationThread,
    KnowledgeAudience,
    MessageRole,
    User,
)
from app.repositories import conversation_repository as repo
from app.repositories import product_repository
from app.services import conversation_service, product_service

logger = logging.getLogger("app.ai")


async def _open_thread(
    session: AsyncSession,
    user: User,
    audience: KnowledgeAudience,
    thread_id: uuid.UUID | None,
) -> ConversationThread:
    if thread_id is None:
        return await conversation_service.create_thread(session, user, audience)
    thread = await repo.get_thread(session, thread_id, user.id)
    if thread is None or thread.audience is not audience:
        raise NotFoundError("Conversation not found")
    return thread


async def _lock(
    session: AsyncSession, settings: Settings, thread_id: uuid.UUID, user: User
) -> ConversationThread:
    await session.execute(
        text(f"SET LOCAL lock_timeout = '{int(settings.agent_lock_timeout_seconds)}s'")
    )
    try:
        thread = await repo.lock_thread_for_run(session, thread_id, user.id)
    except DBAPIError as error:
        if "lock timeout" in str(error).lower():
            raise ConflictError(
                "This conversation is busy with another request; try again in a moment"
            ) from None
        raise
    if thread is None:
        raise NotFoundError("Conversation not found")
    return thread


async def _run(
    session: AsyncSession,
    saver: PostgresCheckpointSaver,
    settings: Settings,
    thread: ConversationThread,
    graph: Any,
    graph_input: dict[str, Any],
    *,
    discard_thread_on_failure: bool = False,
) -> dict[str, Any]:
    """Run the graph. A failed run is rolled back; when `discard_thread_on_failure` is
    set (the request created this conversation) the empty conversation goes too."""
    if (
        await repo.count_messages(session, thread.id)
        >= settings.agent_max_thread_messages
    ):
        raise ConflictError("This conversation is full; start a new conversation")
    before = await saver.alatest_id(thread.id)
    config = {
        "configurable": {"thread_id": str(thread.id)},
        "recursion_limit": settings.agent_recursion_limit,
    }
    try:
        return await graph.ainvoke(graph_input, config, durability="sync")
    except GraphRecursionError:
        await _undo(session, saver, thread, before, discard_thread_on_failure)
        raise AIResponseError("The assistant could not finish this request") from None
    except Exception:
        await _undo(session, saver, thread, before, discard_thread_on_failure)
        raise


async def _undo(
    session: AsyncSession,
    saver: PostgresCheckpointSaver,
    thread: ConversationThread,
    before: str | None,
    discard_thread: bool,
) -> None:
    thread_id, user_id = thread.id, thread.user_id
    # Delete this run's checkpoints while the conversation lock is still held (the
    # saver uses its own sessions and only touches checkpoint rows, so it cannot block
    # on our lock); rolling back first would let another request save checkpoints that
    # this cleanup then removes.
    await saver.adelete_after(thread_id, before)
    await session.rollback()
    if discard_thread:
        # Only a conversation created by this very request: nobody else has its id yet.
        await session.execute(
            delete(ConversationThread).where(
                ConversationThread.id == thread_id,
                ConversationThread.user_id == user_id,
            )
        )
        await session.commit()


async def _record(
    session: AsyncSession,
    thread: ConversationThread,
    user_text: str,
    assistant_text: str,
    extra: dict[str, Any],
) -> None:
    seq = await repo.next_seq(session, thread.id)
    session.add_all(
        [
            ConversationMessage(thread_id=thread.id, seq=seq, role=MessageRole.USER, content=user_text),
            ConversationMessage(
                thread_id=thread.id, seq=seq + 1, role=MessageRole.ASSISTANT,
                content=assistant_text, extra=extra,
            ),
        ]
    )  # fmt: skip
    thread.title = thread.title or user_text[:80]
    await session.commit()


async def chat_search(
    session: AsyncSession,
    user: User,
    settings: Settings,
    chat: ChatProvider,
    embedder: EmbeddingProvider,
    saver: PostgresCheckpointSaver,
    message: str,
    thread_id: uuid.UUID | None,
) -> SearchAgentResponse:
    text_ = validate_query(message, settings.ai_max_query_chars)
    thread = await _open_thread(session, user, KnowledgeAudience.BUYER, thread_id)
    thread = await _lock(session, settings, thread.id, user)
    graph = build_search_graph(SearchDeps(session, settings, chat, embedder), saver)
    state = await _run(
        session,
        saver,
        settings,
        thread,
        graph,
        {"messages": [HumanMessage(text_)]},
        discard_thread_on_failure=thread_id is None,
    )
    reply = state["reply"]
    ids = set(reply["product_ids"])
    products = [
        ProductCard.model_validate(p) for p in state["products"] if p["id"] in ids
    ]
    sources = [SourceOut.model_validate(c) for c in reply["citations"]]
    await _record(
        session, thread, text_, reply["message"],
        {"intent": reply["intent"], "product_ids": reply["product_ids"],
         "sources": [s.model_dump() for s in sources]},
    )  # fmt: skip
    return SearchAgentResponse(
        thread_id=thread.id, intent=reply["intent"], message=reply["message"],
        products=products, sources=sources, warnings=reply["notes"],
    )  # fmt: skip


def _seed_draft(product: Any) -> dict[str, Any]:
    def money(value: Any) -> str | None:
        return None if value is None else f"{value:.2f}"

    return {
        "title": product.title,
        "description": product.description,
        "category_name": product.category.name,
        "category_id": str(product.category_id),
        "listing_type": product.listing_type.value,
        "price": money(product.price),
        "starting_price": money(product.starting_price),
        "reserve_price": money(product.reserve_price),
        "buy_now_price": money(product.buy_now_price),
        "stock": product.stock,
        "specifications": {
            k: str(v) for k, v in (product.specifications or {}).items()
        },
        "auction_start_at": product.auction_start_at.isoformat()
        if product.auction_start_at
        else None,
        "auction_end_at": product.auction_end_at.isoformat()
        if product.auction_end_at
        else None,
    }


async def chat_listing(
    session: AsyncSession,
    user: User,
    settings: Settings,
    chat: ChatProvider,
    embedder: EmbeddingProvider,
    saver: PostgresCheckpointSaver,
    request: ListingChatRequest,
) -> ListingAgentResponse:
    text_ = validate_query(request.message, settings.ai_max_query_chars)
    seed: dict[str, Any] | None = None
    if request.product_id is not None:  # the seller's own product (or 404)
        product = product_service.authorize_owner(
            user, await product_repository.get(session, request.product_id)
        )
        seed = _seed_draft(product)
    thread = await _open_thread(
        session, user, KnowledgeAudience.SELLER, request.thread_id
    )
    thread = await _lock(session, settings, thread.id, user)
    graph = build_listing_graph(
        ListingDeps(session, user, settings, chat, embedder), saver
    )
    graph_input: dict[str, Any] = {"messages": [HumanMessage(text_)]}
    if seed is not None:
        graph_input["draft"] = seed
    state = await _run(
        session,
        saver,
        settings,
        thread,
        graph,
        graph_input,
        discard_thread_on_failure=request.thread_id is None,
    )
    reply = state["reply"]
    draft = ListingDraft.model_validate(state.get("draft") or {})
    missing, errors = state.get("missing", []), state.get("errors", [])
    intent = reply["intent"]
    answer = state.get("answer")
    chunks = state.get("knowledge", [])
    sources = (
        [SourceOut.model_validate(c) for c in answer["citations"]]
        if answer
        else [
            SourceOut(chunk_id=c["chunk_id"], source=c["source"], title=c["title"])
            for c in chunks
        ]
    )
    await _record(
        session, thread, text_, reply["message"],
        {"intent": intent, "missing": missing, "errors": errors,
         "sources": [s.model_dump() for s in sources]},
    )  # fmt: skip
    return ListingAgentResponse(
        thread_id=thread.id, intent=intent, message=reply["message"], draft=draft,
        ready=intent in ("DRAFT", "IMPROVE_DESCRIPTION") and bool(draft.category_id) and not missing and not errors,
        missing=missing, errors=errors, sources=sources, warnings=state.get("notes", []),
    )  # fmt: skip


async def list_threads(
    session: AsyncSession, user: User, audience: KnowledgeAudience
) -> list[ConversationThread]:
    return await repo.list_threads(session, user.id, audience, 50)


async def thread_detail(
    session: AsyncSession,
    user: User,
    saver: PostgresCheckpointSaver,
    audience: KnowledgeAudience,
    thread_id: uuid.UUID,
) -> ThreadDetail:
    thread = await _open_thread(session, user, audience, thread_id)
    messages = await repo.recent_messages(session, thread.id, 500)
    draft = None
    if audience is KnowledgeAudience.SELLER:
        saved = await saver.aget_tuple({"configurable": {"thread_id": str(thread.id)}})
        values = saved.checkpoint["channel_values"] if saved else {}
        draft = ListingDraft.model_validate(values.get("draft") or {})
    return ThreadDetail.model_validate(
        {"thread": thread, "messages": messages, "draft": draft}, from_attributes=True
    )


async def delete_thread(
    session: AsyncSession, user: User, audience: KnowledgeAudience, thread_id: uuid.UUID
) -> None:
    thread = await _open_thread(session, user, audience, thread_id)
    await session.delete(
        thread
    )  # messages and checkpoints go with it (ON DELETE CASCADE)
    await session.commit()
