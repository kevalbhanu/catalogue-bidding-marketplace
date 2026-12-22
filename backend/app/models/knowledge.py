import uuid
from enum import StrEnum

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin, utcnow
from app.models.product import _enum

# Width of the stored vectors. Embedding providers are configured to produce exactly
# this many dimensions (EMBEDDING_DIMENSIONS); changing it needs a migration and a
# re-ingestion of every document.
VECTOR_DIMENSIONS = 768


class KnowledgeAudience(StrEnum):
    BUYER = "BUYER"
    SELLER = "SELLER"


class KnowledgeStatus(StrEnum):
    DRAFT = "DRAFT"  # stored, never retrieved
    PUBLISHED = "PUBLISHED"  # the only status retrieval returns
    ARCHIVED = "ARCHIVED"  # inactive, never retrieved


class KnowledgeDocType(StrEnum):
    GUIDE = "GUIDE"
    FAQ = "FAQ"
    POLICY = "POLICY"
    REFERENCE = "REFERENCE"


class KnowledgeDocument(TimestampMixin, Base):
    """A knowledge document. Buyer and seller knowledge share this table and the chunk
    table below; `audience` (plus category/doc type/status) is what separates them."""

    __tablename__ = "knowledge_documents"
    __table_args__ = (
        # The same text cannot be ingested twice for one audience under another source.
        UniqueConstraint(
            "audience", "content_hash", name="uq_knowledge_documents_audience_hash"
        ),
        CheckConstraint("version >= 1", name="version_positive"),
        CheckConstraint("chunk_count >= 0", name="chunk_count_non_negative"),
        Index("ix_knowledge_documents_audience_status", "audience", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    source: Mapped[str] = mapped_column(
        String(255), unique=True
    )  # stable ingestion key
    title: Mapped[str] = mapped_column(String(200))
    audience: Mapped[KnowledgeAudience] = mapped_column(
        _enum(KnowledgeAudience, "audience")
    )
    category: Mapped[str | None] = mapped_column(String(80), index=True)
    doc_type: Mapped[KnowledgeDocType] = mapped_column(
        _enum(KnowledgeDocType, "doc_type")
    )
    status: Mapped[KnowledgeStatus] = mapped_column(
        _enum(KnowledgeStatus, "status"),
        default=KnowledgeStatus.DRAFT,
        server_default=KnowledgeStatus.DRAFT.value,
    )
    content: Mapped[str] = mapped_column(Text)
    content_hash: Mapped[str] = mapped_column(String(64))
    embedding_model: Mapped[str] = mapped_column(String(100))
    version: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    chunk_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )

    chunks: Mapped[list["KnowledgeChunk"]] = relationship(
        back_populates="document",
        order_by="KnowledgeChunk.chunk_index",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )


class KnowledgeChunk(Base):
    __tablename__ = "knowledge_chunks"
    __table_args__ = (
        UniqueConstraint(
            "document_id", "chunk_index", name="uq_knowledge_chunks_document_index"
        ),
        Index(
            "ix_knowledge_chunks_embedding",
            "embedding",
            postgresql_using="hnsw",
            postgresql_ops={"embedding": "vector_cosine_ops"},
            postgresql_with={"m": 16, "ef_construction": 64},
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    document_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("knowledge_documents.id", ondelete="CASCADE"), index=True
    )
    chunk_index: Mapped[int] = mapped_column(Integer)
    content: Mapped[str] = mapped_column(Text)
    embedding: Mapped[list[float]] = mapped_column(Vector(VECTOR_DIMENSIONS))
    created_at = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now()
    )

    document: Mapped[KnowledgeDocument] = relationship(back_populates="chunks")
