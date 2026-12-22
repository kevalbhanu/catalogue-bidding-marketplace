"""Agent endpoints. The buyer Search Agent and the seller Listing Agent are separate
route groups with separate roles; both resolve every conversation through the caller's
own user id (see `agent_service`) and writes require CSRF like the rest of the API."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, status

from app.ai.graph.checkpointer import PostgresCheckpointSaver, get_checkpoint_saver
from app.ai.providers import (
    ChatProvider,
    EmbeddingProvider,
    get_chat_provider,
    get_embedding_provider,
)
from app.ai.schemas.agents import (
    ChatRequest,
    ListingAgentResponse,
    ListingChatRequest,
    SearchAgentResponse,
    ThreadDetail,
    ThreadOut,
)
from app.core.config import Settings, get_settings
from app.core.dependencies import BuyerUser, CsrfProtected, DbSession, SellerUser
from app.models import KnowledgeAudience
from app.services import agent_service

router = APIRouter(prefix="/api/agents", tags=["agents"])

SettingsDep = Annotated[Settings, Depends(get_settings)]
Chat = Annotated[ChatProvider, Depends(get_chat_provider)]
Embedder = Annotated[EmbeddingProvider, Depends(get_embedding_provider)]
Saver = Annotated[PostgresCheckpointSaver, Depends(get_checkpoint_saver)]


# ------------------------------------------------------------------ Search Agent (buyers)
@router.post("/search/chat", response_model=SearchAgentResponse)
async def search_chat(
    data: ChatRequest,
    user: BuyerUser,
    _csrf: CsrfProtected,
    db: DbSession,
    settings: SettingsDep,
    chat: Chat,
    embedder: Embedder,
    saver: Saver,
) -> SearchAgentResponse:
    return await agent_service.chat_search(
        db, user, settings, chat, embedder, saver, data.message, data.thread_id
    )


@router.get("/search/threads", response_model=list[ThreadOut])
async def search_threads(user: BuyerUser, db: DbSession) -> list[ThreadOut]:
    threads = await agent_service.list_threads(db, user, KnowledgeAudience.BUYER)
    return [ThreadOut.model_validate(t) for t in threads]


@router.get("/search/threads/{thread_id}", response_model=ThreadDetail)
async def search_thread(
    thread_id: uuid.UUID, user: BuyerUser, db: DbSession, saver: Saver
) -> ThreadDetail:
    return await agent_service.thread_detail(
        db, user, saver, KnowledgeAudience.BUYER, thread_id
    )


@router.delete("/search/threads/{thread_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_search_thread(
    thread_id: uuid.UUID, user: BuyerUser, _csrf: CsrfProtected, db: DbSession
) -> None:
    await agent_service.delete_thread(db, user, KnowledgeAudience.BUYER, thread_id)


# ---------------------------------------------------------------- Listing Agent (sellers)
@router.post("/listing/chat", response_model=ListingAgentResponse)
async def listing_chat(
    data: ListingChatRequest,
    user: SellerUser,
    _csrf: CsrfProtected,
    db: DbSession,
    settings: SettingsDep,
    chat: Chat,
    embedder: Embedder,
    saver: Saver,
) -> ListingAgentResponse:
    return await agent_service.chat_listing(
        db, user, settings, chat, embedder, saver, data
    )


@router.get("/listing/threads", response_model=list[ThreadOut])
async def listing_threads(user: SellerUser, db: DbSession) -> list[ThreadOut]:
    threads = await agent_service.list_threads(db, user, KnowledgeAudience.SELLER)
    return [ThreadOut.model_validate(t) for t in threads]


@router.get("/listing/threads/{thread_id}", response_model=ThreadDetail)
async def listing_thread(
    thread_id: uuid.UUID, user: SellerUser, db: DbSession, saver: Saver
) -> ThreadDetail:
    return await agent_service.thread_detail(
        db, user, saver, KnowledgeAudience.SELLER, thread_id
    )


@router.delete("/listing/threads/{thread_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_listing_thread(
    thread_id: uuid.UUID, user: SellerUser, _csrf: CsrfProtected, db: DbSession
) -> None:
    await agent_service.delete_thread(db, user, KnowledgeAudience.SELLER, thread_id)
