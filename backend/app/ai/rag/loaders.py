"""Document loading with langchain-core's `Blob` (maintained, no extra dependency).

Only plain-text knowledge formats are accepted (.txt and Markdown, read as UTF-8).
PDF/HTML are out of scope: they need extra parsers and more attack surface. Bytes are
decoded in memory; no file name from the client is ever used on disk.
"""

from pathlib import Path

from langchain_core.documents import Document
from langchain_core.documents.base import Blob

from app.ai.safety import clean_text
from app.core.errors import DomainValidationError, UnsupportedMediaError

ALLOWED_SUFFIXES = {".txt", ".md", ".markdown"}


def load_document(data: bytes, filename: str, source: str) -> Document:
    if Path(filename).suffix.lower() not in ALLOWED_SUFFIXES:
        raise UnsupportedMediaError(
            "Only .txt and .md knowledge documents are supported"
        )
    try:
        raw = Blob.from_data(data, encoding="utf-8").as_string()
    except UnicodeDecodeError:
        raise DomainValidationError("The document must be UTF-8 text") from None
    raw = raw.lstrip("\ufeff")  # byte-order mark some editors add
    text = clean_text(raw).strip()
    if not text:
        raise DomainValidationError("The document is empty")
    return Document(page_content=text, metadata={"source": source})
