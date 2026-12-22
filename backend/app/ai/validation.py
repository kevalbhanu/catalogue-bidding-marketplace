"""Validation of model output against what was actually retrieved."""

import re

from app.ai.errors import AIResponseError
from app.ai.schemas.rag import GroundedAnswer, RetrievedChunk


def _squash(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip().casefold()


def validate_grounded_answer(
    answer: GroundedAnswer, chunks: list[RetrievedChunk]
) -> GroundedAnswer:
    """Reject answers that are empty, uncited, or cite things we never retrieved.

    This catches fabricated sources and fabricated quotations. It cannot prove that the
    prose is a faithful summary of the cited text; that remains a known limitation.
    """
    if not answer.answer.strip():
        raise AIResponseError("The model returned an empty answer")
    if not answer.insufficient_context and not answer.citations:
        raise AIResponseError("The model answer cites no source")
    # Every supplied citation must be real, even on an "insufficient context" answer.
    by_id = {str(chunk.chunk_id): chunk for chunk in chunks}
    for citation in answer.citations:
        chunk = by_id.get(citation.chunk_id)
        if chunk is None:
            raise AIResponseError("The model cited a source that was not retrieved")
        if citation.quote and _squash(citation.quote) not in _squash(chunk.content):
            raise AIResponseError(
                "The model quoted text that is not in the cited source"
            )
    return answer
