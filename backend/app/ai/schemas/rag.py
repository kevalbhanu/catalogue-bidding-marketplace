"""Structured shapes the model must return, and the retrieval result type."""

import uuid

from pydantic import BaseModel, ConfigDict, Field


class RetrievedChunk(BaseModel):
    chunk_id: uuid.UUID
    document_id: uuid.UUID
    chunk_index: int
    source: str
    title: str
    audience: str
    category: str | None
    doc_type: str
    content: str
    score: float  # cosine similarity, higher is closer


class Citation(BaseModel):
    chunk_id: str = Field(min_length=1, max_length=64)
    quote: str | None = Field(default=None, max_length=300)


class GroundedAnswer(BaseModel):
    """What the model must return for a knowledge-grounded question."""

    model_config = ConfigDict(extra="ignore")

    answer: str = Field(min_length=1, max_length=4000)
    citations: list[Citation] = Field(default_factory=list, max_length=10)
    insufficient_context: bool = False
