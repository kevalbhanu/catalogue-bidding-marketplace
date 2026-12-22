"""Knowledge documents: ingestion, lifecycle and retrieval for both audiences.

Ingestion is an upsert keyed by `source`:
  created           new source
  unchanged         same text, same embedding model, same metadata: nothing is embedded
  metadata_updated  same text: metadata changes apply without re-embedding
  updated           new text (or a new embedding model): chunks are replaced atomically
Embedding calls (slow, remote) happen before any row is locked or written; the database
work afterwards is one short transaction, so a provider failure leaves the previous
version of a document fully intact.
"""

import hashlib
import logging
import time
import uuid

from langchain_core.documents import Document
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.errors import AIConfigurationError, AIResponseError
from app.ai.providers.base import EmbeddingProvider
from app.ai.rag.chunking import split_document
from app.ai.safety import scan_for_injection, validate_query
from app.ai.schemas.rag import RetrievedChunk
from app.core.config import Settings
from app.core.errors import ConflictError, DomainValidationError, NotFoundError
from app.models import (
    VECTOR_DIMENSIONS,
    KnowledgeAudience,
    KnowledgeDocType,
    KnowledgeDocument,
    KnowledgeStatus,
    User,
)
from app.repositories import knowledge_repository as repo
from app.schemas.knowledge import (
    KnowledgeDocumentOut,
    KnowledgeMetadata,
    KnowledgeUpdate,
)
from app.schemas.product import Page

logger = logging.getLogger("app.ai")

_METADATA_FIELDS = ("title", "audience", "category", "doc_type", "status")


def _check_dimensions(embedder: EmbeddingProvider) -> None:
    if embedder.dimensions != VECTOR_DIMENSIONS:
        raise AIConfigurationError(
            f"EMBEDDING_DIMENSIONS={embedder.dimensions} does not match the "
            f"database vector size ({VECTOR_DIMENSIONS}); a migration is required"
        )


def content_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


async def ingest_document(
    session: AsyncSession,
    embedder: EmbeddingProvider,
    settings: Settings,
    admin: User,
    meta: KnowledgeMetadata,
    document: Document,
) -> tuple[str, KnowledgeDocument, list[str]]:
    """Returns (action, document, warnings)."""
    _check_dimensions(embedder)
    text = document.page_content
    if len(text.encode("utf-8")) > settings.ai_max_document_bytes:
        raise DomainValidationError("The document is too large")
    digest = content_hash(text)
    warnings = [
        f"Possible prompt-injection pattern: {name}"
        for name in scan_for_injection(text)
    ]
    existing = await repo.get_by_source(session, meta.source)

    duplicate = await repo.find_by_hash(session, meta.audience, digest)
    if duplicate and (existing is None or duplicate.id != existing.id):
        raise ConflictError(
            f"The same text is already ingested as '{duplicate.source}'"
        )

    if (
        existing
        and existing.content_hash == digest
        and existing.embedding_model == embedder.model_name
        and existing.chunk_count > 0
    ):
        changed = _apply_metadata(existing, meta)
        if not changed:
            return "unchanged", existing, warnings
        await session.commit()
        return "metadata_updated", existing, warnings

    chunks = split_document(document, settings)
    started = time.perf_counter()
    vectors = await embedder.embed_documents([c.page_content for c in chunks])
    if len(vectors) != len(chunks):
        raise AIResponseError(
            "The embedding provider returned the wrong number of vectors"
        )
    logger.info(
        "knowledge embed source=%s chunks=%d ms=%d",
        meta.source,
        len(chunks),
        int((time.perf_counter() - started) * 1000),
    )
    rows = [(c.page_content, v) for c, v in zip(chunks, vectors, strict=True)]

    try:
        if existing:
            locked = await repo.get(session, existing.id, for_update=True)
            if locked is None:  # deleted while we were embedding
                raise ConflictError("The document was deleted during ingestion; retry")
            action, target = "updated", locked
            target.version += 1
        else:
            action = "created"
            target = KnowledgeDocument(
                created_by_id=admin.id, version=1, status=KnowledgeStatus.DRAFT
            )
            session.add(target)
        _apply_metadata(target, meta)
        target.content = text
        target.content_hash = digest
        target.embedding_model = embedder.model_name
        target.chunk_count = len(rows)
        await session.flush()
        await repo.replace_chunks(session, target.id, rows)
        await session.commit()
    except IntegrityError:
        await session.rollback()
        raise ConflictError(
            "A document with this source or text already exists"
        ) from None
    return action, target, warnings


def _apply_metadata(document: KnowledgeDocument, meta: KnowledgeMetadata) -> bool:
    changed = False
    for field in _METADATA_FIELDS:
        value = getattr(meta, field)
        if field == "status" and value is None:
            continue  # not supplied: keep the stored status
        if getattr(document, field, None) != value:
            setattr(document, field, value)
            changed = True
    if document.source != meta.source:
        document.source = meta.source
    return changed


async def get_document(
    session: AsyncSession, document_id: uuid.UUID
) -> KnowledgeDocument:
    document = await repo.get(session, document_id)
    if document is None:
        raise NotFoundError("Knowledge document not found")
    return document


async def list_documents(
    session: AsyncSession,
    *,
    audience: KnowledgeAudience | None,
    status: KnowledgeStatus | None,
    page: int,
    page_size: int,
) -> Page[KnowledgeDocumentOut]:
    items, total = await repo.list_documents(
        session, audience=audience, status=status, page=page, page_size=page_size
    )
    return Page[KnowledgeDocumentOut](
        items=[KnowledgeDocumentOut.model_validate(d) for d in items],
        total=total,
        page=page,
        page_size=page_size,
        total_pages=-(-total // page_size),
    )


async def update_document(
    session: AsyncSession, document_id: uuid.UUID, data: KnowledgeUpdate
) -> KnowledgeDocument:
    """Metadata only. Publishing, archiving or changing the audience never re-embeds."""
    document = await repo.get(session, document_id, for_update=True)
    if document is None:
        raise NotFoundError("Knowledge document not found")
    changes = data.model_dump(exclude_unset=True)
    for field, value in changes.items():
        if value is None and field != "category":
            raise DomainValidationError(f"{field} must not be null")
        setattr(document, field, value)
    if document.status is KnowledgeStatus.PUBLISHED and document.chunk_count < 1:
        raise DomainValidationError("A document without chunks cannot be published")
    try:
        await session.commit()
    except IntegrityError:
        await session.rollback()
        raise ConflictError(
            "The same text is already ingested for that audience"
        ) from None
    return document


async def delete_document(session: AsyncSession, document_id: uuid.UUID) -> None:
    document = await repo.get(session, document_id, for_update=True)
    if document is None:
        raise NotFoundError("Knowledge document not found")
    await repo.delete_document(
        session, document
    )  # chunks go with it (ON DELETE CASCADE)
    await session.commit()


async def retrieve(
    session: AsyncSession,
    embedder: EmbeddingProvider,
    settings: Settings,
    *,
    query: str,
    audience: KnowledgeAudience,
    top_k: int | None = None,
    category: str | None = None,
    doc_type: KnowledgeDocType | None = None,
) -> list[RetrievedChunk]:
    """Semantic search over PUBLISHED documents of one audience, best match first."""
    _check_dimensions(embedder)
    query = validate_query(query, settings.ai_max_query_chars)
    limit = top_k or settings.rag_top_k
    if limit > settings.rag_max_top_k:
        raise DomainValidationError(f"top_k must be at most {settings.rag_max_top_k}")
    compatible, stale = await repo.count_published(
        session, audience, embedder.model_name
    )
    if stale and not compatible:  # fail before spending an embedding call
        raise ConflictError(
            f"Published {audience.value.lower()} knowledge was embedded with a different "
            f"model than the configured '{embedder.model_name}'. Re-ingest those "
            "documents (POST /api/ai/knowledge/documents) to make them searchable."
        )
    if stale:
        logger.warning(
            "knowledge retrieve skipped %d published document(s) embedded with another "
            "model; re-ingest them",
            stale,
        )
    started = time.perf_counter()
    vector = await embedder.embed_query(query)
    rows = await repo.search(
        session,
        vector,
        audience=audience,
        category=category,
        doc_type=doc_type,
        embedding_model=embedder.model_name,
        limit=limit,
    )
    results = [
        RetrievedChunk(
            chunk_id=chunk.id,
            document_id=doc.id,
            chunk_index=chunk.chunk_index,
            source=doc.source,
            title=doc.title,
            audience=doc.audience.value,
            category=doc.category,
            doc_type=doc.doc_type.value,
            content=chunk.content,
            score=1.0 - distance,
        )
        for chunk, doc, distance in rows
        if 1.0 - distance >= settings.rag_min_score
    ]
    flagged = sum(1 for r in results if scan_for_injection(r.content))
    logger.info(
        "knowledge retrieve audience=%s k=%d returned=%d flagged=%d ms=%d",
        audience.value,
        limit,
        len(results),
        flagged,
        int((time.perf_counter() - started) * 1000),
    )
    return results
