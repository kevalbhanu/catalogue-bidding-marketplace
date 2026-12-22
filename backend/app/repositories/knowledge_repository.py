import uuid

from sqlalchemy import delete, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import (
    KnowledgeAudience,
    KnowledgeChunk,
    KnowledgeDocType,
    KnowledgeDocument,
    KnowledgeStatus,
)

# Repository methods never commit; the service layer owns the transaction.


async def get(
    session: AsyncSession, document_id: uuid.UUID, *, for_update: bool = False
) -> KnowledgeDocument | None:
    statement = select(KnowledgeDocument).where(KnowledgeDocument.id == document_id)
    if for_update:
        statement = statement.with_for_update()
    return await session.scalar(statement.execution_options(populate_existing=True))


async def get_by_source(session: AsyncSession, source: str) -> KnowledgeDocument | None:
    return await session.scalar(
        select(KnowledgeDocument)
        .where(KnowledgeDocument.source == source)
        .execution_options(populate_existing=True)
    )


async def find_by_hash(
    session: AsyncSession, audience: KnowledgeAudience, content_hash: str
) -> KnowledgeDocument | None:
    return await session.scalar(
        select(KnowledgeDocument).where(
            KnowledgeDocument.audience == audience,
            KnowledgeDocument.content_hash == content_hash,
        )
    )


async def list_documents(
    session: AsyncSession,
    *,
    audience: KnowledgeAudience | None,
    status: KnowledgeStatus | None,
    page: int,
    page_size: int,
) -> tuple[list[KnowledgeDocument], int]:
    filters = []
    if audience:
        filters.append(KnowledgeDocument.audience == audience)
    if status:
        filters.append(KnowledgeDocument.status == status)
    total = await session.scalar(
        select(func.count(KnowledgeDocument.id)).where(*filters)
    )
    rows = await session.scalars(
        select(KnowledgeDocument)
        .where(*filters)
        .order_by(KnowledgeDocument.created_at.desc(), KnowledgeDocument.id)
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    return list(rows), total or 0


async def replace_chunks(
    session: AsyncSession,
    document_id: uuid.UUID,
    chunks: list[tuple[str, list[float]]],
) -> None:
    await session.execute(
        delete(KnowledgeChunk).where(KnowledgeChunk.document_id == document_id)
    )
    session.add_all(
        KnowledgeChunk(
            document_id=document_id,
            chunk_index=index,
            content=content,
            embedding=vector,
        )
        for index, (content, vector) in enumerate(chunks)
    )
    await session.flush()


async def delete_document(session: AsyncSession, document: KnowledgeDocument) -> None:
    await session.execute(
        delete(KnowledgeDocument).where(KnowledgeDocument.id == document.id)
    )


async def count_published(
    session: AsyncSession, audience: KnowledgeAudience, embedding_model: str
) -> tuple[int, int]:
    """(documents embedded with `embedding_model`, documents embedded with another)."""
    same = KnowledgeDocument.embedding_model == embedding_model
    row = (
        await session.execute(
            select(
                func.count(KnowledgeDocument.id).filter(same),
                func.count(KnowledgeDocument.id).filter(~same),
            ).where(
                KnowledgeDocument.status == KnowledgeStatus.PUBLISHED,
                KnowledgeDocument.audience == audience,
            )
        )
    ).one()
    return row[0], row[1]


async def search(
    session: AsyncSession,
    vector: list[float],
    *,
    audience: KnowledgeAudience,
    category: str | None,
    doc_type: KnowledgeDocType | None,
    embedding_model: str,
    limit: int,
) -> list[tuple[KnowledgeChunk, KnowledgeDocument, float]]:
    """Nearest chunks by cosine distance among PUBLISHED documents of one audience that
    were embedded with `embedding_model` (vectors of different models are not comparable)."""
    # Filtering after an approximate (HNSW) scan can return fewer rows than asked for;
    # iterative scan keeps scanning until the filters are satisfied.
    await session.execute(text("SET LOCAL hnsw.iterative_scan = relaxed_order"))
    distance = KnowledgeChunk.embedding.cosine_distance(vector)
    filters = [
        KnowledgeDocument.status == KnowledgeStatus.PUBLISHED,
        KnowledgeDocument.audience == audience,
        KnowledgeDocument.embedding_model == embedding_model,
    ]
    if category:
        filters.append(KnowledgeDocument.category == category)
    if doc_type:
        filters.append(KnowledgeDocument.doc_type == doc_type)
    rows = await session.execute(
        select(KnowledgeChunk, KnowledgeDocument, distance.label("distance"))
        .join(KnowledgeDocument, KnowledgeDocument.id == KnowledgeChunk.document_id)
        .where(*filters)
        .order_by(distance, KnowledgeChunk.id)
        .limit(limit)
    )
    return [(chunk, doc, float(dist)) for chunk, doc, dist in rows.all()]
