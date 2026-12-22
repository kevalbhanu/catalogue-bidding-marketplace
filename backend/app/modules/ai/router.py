"""AI foundation endpoints. Everything here is ADMIN-only: knowledge management writes
to a shared store both assistants read, and the retrieval/answer endpoints spend
provider tokens. Buyer and seller assistants (Phase 7) get their own endpoints."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, Query, Response, UploadFile, status
from pydantic import ValidationError

from app.ai.providers import (
    ChatProvider,
    EmbeddingProvider,
    get_chat_provider,
    get_embedding_provider,
)
from app.ai.providers.factory import is_configured
from app.ai.providers.gemini import DEFAULT_CHAT_MODEL, DEFAULT_EMBEDDING_MODEL
from app.ai.rag.loaders import load_document
from app.core.config import Settings, get_settings
from app.core.dependencies import AdminUser, CsrfProtected, DbSession
from app.core.errors import DomainValidationError, PayloadTooLargeError
from app.models import KnowledgeAudience, KnowledgeDocType, KnowledgeStatus
from app.schemas.knowledge import (
    AIStatus,
    AnswerResponse,
    IngestResult,
    KnowledgeDocumentOut,
    KnowledgeMetadata,
    KnowledgeUpdate,
    RetrievedChunkOut,
    SearchRequest,
    SearchResponse,
)
from app.schemas.product import Page
from app.services import knowledge_service, rag_service

router = APIRouter(prefix="/api/ai", tags=["ai"])

SettingsDep = Annotated[Settings, Depends(get_settings)]
Embedder = Annotated[EmbeddingProvider, Depends(get_embedding_provider)]
Chat = Annotated[ChatProvider, Depends(get_chat_provider)]


@router.get("/status", response_model=AIStatus)
async def ai_status(_admin: AdminUser, settings: SettingsDep) -> AIStatus:
    return AIStatus(
        chat_provider=settings.llm_provider,
        chat_model=settings.llm_model or DEFAULT_CHAT_MODEL,
        embedding_provider=settings.embedding_provider,
        embedding_model=settings.embedding_model or DEFAULT_EMBEDDING_MODEL,
        embedding_dimensions=settings.embedding_dimensions,
        api_key_configured=is_configured(settings),
        chunk_size=settings.rag_chunk_size,
        chunk_overlap=settings.rag_chunk_overlap,
        top_k=settings.rag_top_k,
        max_top_k=settings.rag_max_top_k,
        min_score=settings.rag_min_score,
        timeout_seconds=settings.ai_timeout_seconds,
        max_retries=settings.ai_max_retries,
    )


@router.post("/knowledge/documents", response_model=IngestResult)
async def ingest_document(
    _admin: AdminUser,
    _csrf: CsrfProtected,
    db: DbSession,
    settings: SettingsDep,
    embedder: Embedder,
    response: Response,
    file: Annotated[UploadFile, File(description=".txt or .md, UTF-8")],
    source: Annotated[str, Form()],
    title: Annotated[str, Form()],
    audience: Annotated[KnowledgeAudience, Form()],
    doc_type: Annotated[KnowledgeDocType, Form()],
    category: Annotated[str | None, Form()] = None,
    publication_status: Annotated[KnowledgeStatus | None, Form(alias="status")] = None,
) -> IngestResult:
    """Upsert by `source`: 201 when created, 200 otherwise (`action` says what happened).
    Submitted metadata replaces the stored metadata. `status` is optional: a new document
    defaults to DRAFT and an existing one keeps its current status unless one is sent."""
    try:
        meta = KnowledgeMetadata(
            source=source,
            title=title,
            audience=audience,
            doc_type=doc_type,
            category=category or None,
            status=publication_status,
        )
    except ValidationError as error:
        first = error.errors()[0]
        raise DomainValidationError(
            f"{'.'.join(str(p) for p in first['loc'])}: {first['msg']}"
        ) from None
    data = await file.read(settings.ai_max_document_bytes + 1)
    if len(data) > settings.ai_max_document_bytes:
        raise PayloadTooLargeError(
            f"The document must be at most {settings.ai_max_document_bytes} bytes"
        )
    document = load_document(data, file.filename or "", meta.source)
    action, stored, warnings = await knowledge_service.ingest_document(
        db, embedder, settings, _admin, meta, document
    )
    response.status_code = (
        status.HTTP_201_CREATED if action == "created" else status.HTTP_200_OK
    )
    return IngestResult(
        action=action,
        document=KnowledgeDocumentOut.model_validate(stored),
        warnings=warnings,
    )


@router.get("/knowledge/documents", response_model=Page[KnowledgeDocumentOut])
async def list_documents(
    _admin: AdminUser,
    db: DbSession,
    audience: KnowledgeAudience | None = None,
    publication_status: Annotated[KnowledgeStatus | None, Query(alias="status")] = None,
    page: Annotated[int, Query(ge=1, le=100_000)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
) -> Page[KnowledgeDocumentOut]:
    return await knowledge_service.list_documents(
        db,
        audience=audience,
        status=publication_status,
        page=page,
        page_size=page_size,
    )


@router.get("/knowledge/documents/{document_id}", response_model=KnowledgeDocumentOut)
async def get_document(
    document_id: uuid.UUID, _admin: AdminUser, db: DbSession
) -> KnowledgeDocumentOut:
    return KnowledgeDocumentOut.model_validate(
        await knowledge_service.get_document(db, document_id)
    )


@router.patch("/knowledge/documents/{document_id}", response_model=KnowledgeDocumentOut)
async def update_document(
    document_id: uuid.UUID,
    data: KnowledgeUpdate,
    _admin: AdminUser,
    _csrf: CsrfProtected,
    db: DbSession,
) -> KnowledgeDocumentOut:
    return KnowledgeDocumentOut.model_validate(
        await knowledge_service.update_document(db, document_id, data)
    )


@router.delete(
    "/knowledge/documents/{document_id}", status_code=status.HTTP_204_NO_CONTENT
)
async def delete_document(
    document_id: uuid.UUID, _admin: AdminUser, _csrf: CsrfProtected, db: DbSession
) -> None:
    await knowledge_service.delete_document(db, document_id)


@router.post("/knowledge/search", response_model=SearchResponse)
async def search_knowledge(
    data: SearchRequest,
    _admin: AdminUser,
    _csrf: CsrfProtected,
    db: DbSession,
    settings: SettingsDep,
    embedder: Embedder,
) -> SearchResponse:
    """Retrieval test: PUBLISHED documents of one audience, best match first."""
    chunks = await knowledge_service.retrieve(
        db,
        embedder,
        settings,
        query=data.query,
        audience=data.audience,
        top_k=data.top_k,
        category=data.category,
        doc_type=data.doc_type,
    )
    return SearchResponse(
        results=[RetrievedChunkOut.model_validate(c.model_dump()) for c in chunks]
    )


@router.post("/knowledge/ask", response_model=AnswerResponse)
async def ask_knowledge(
    data: SearchRequest,
    _admin: AdminUser,
    _csrf: CsrfProtected,
    db: DbSession,
    settings: SettingsDep,
    embedder: Embedder,
    chat: Chat,
) -> AnswerResponse:
    """Verification endpoint for grounded answering (the assistants are Phase 7)."""
    return await rag_service.answer_question(
        db,
        chat,
        embedder,
        settings,
        question=data.query,
        audience=data.audience,
        category=data.category,
        doc_type=data.doc_type,
        top_k=data.top_k,
    )
