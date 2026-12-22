import uuid
from datetime import datetime
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from app.models import KnowledgeAudience, KnowledgeDocType, KnowledgeStatus

Source = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True, min_length=1, max_length=255, pattern=r"^[\w./:-]+$"
    ),
]
Title = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)
]
Category = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)
]


class KnowledgeMetadata(BaseModel):
    """Form fields accompanying an uploaded document."""

    model_config = ConfigDict(extra="forbid")

    source: Source
    title: Title
    audience: KnowledgeAudience
    doc_type: KnowledgeDocType
    category: Category | None = None
    # None = not supplied: a new document becomes DRAFT, an existing one keeps its status.
    status: KnowledgeStatus | None = None


class KnowledgeUpdate(BaseModel):
    """Metadata-only change; changing the text means ingesting the same source again."""

    model_config = ConfigDict(extra="forbid")

    title: Title | None = None
    audience: KnowledgeAudience | None = None
    doc_type: KnowledgeDocType | None = None
    category: Category | None = None
    status: KnowledgeStatus | None = None


class KnowledgeDocumentOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    source: str
    title: str
    audience: KnowledgeAudience
    category: str | None
    doc_type: KnowledgeDocType
    status: KnowledgeStatus
    version: int
    chunk_count: int
    embedding_model: str
    created_at: datetime
    updated_at: datetime


class IngestResult(BaseModel):
    action: str  # created | updated | metadata_updated | unchanged
    document: KnowledgeDocumentOut
    warnings: list[str] = []


class SearchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: str
    audience: KnowledgeAudience
    category: Category | None = None
    doc_type: KnowledgeDocType | None = None
    top_k: int | None = Field(default=None, ge=1)


class RetrievedChunkOut(BaseModel):
    chunk_id: uuid.UUID
    document_id: uuid.UUID
    chunk_index: int
    source: str
    title: str
    audience: str
    category: str | None
    doc_type: str
    content: str
    score: float


class SearchResponse(BaseModel):
    results: list[RetrievedChunkOut]


class AnswerCitationOut(BaseModel):
    chunk_id: str
    source: str
    title: str
    quote: str | None


class AnswerResponse(BaseModel):
    answer: str
    insufficient_context: bool
    citations: list[AnswerCitationOut]
    sources_considered: int
    warnings: list[str] = []


class AIStatus(BaseModel):
    """Configuration visible to administrators. Never contains secrets."""

    chat_provider: str
    chat_model: str
    embedding_provider: str
    embedding_model: str
    embedding_dimensions: int
    api_key_configured: bool
    chunk_size: int
    chunk_overlap: int
    top_k: int
    max_top_k: int
    min_score: float
    timeout_seconds: float
    max_retries: int
