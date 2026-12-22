from langchain_core.documents import Document
from langchain_text_splitters import RecursiveCharacterTextSplitter

from app.core.config import Settings
from app.core.errors import DomainValidationError


def split_document(document: Document, settings: Settings) -> list[Document]:
    """Paragraph-aware chunks (RecursiveCharacterTextSplitter: paragraphs, lines, words)."""
    splitter = RecursiveCharacterTextSplitter(
        chunk_size=settings.rag_chunk_size,
        chunk_overlap=settings.rag_chunk_overlap,
        add_start_index=True,
    )
    chunks = [c for c in splitter.split_documents([document]) if c.page_content.strip()]
    if not chunks:
        raise DomainValidationError("The document produced no text chunks")
    if len(chunks) > settings.rag_max_chunks_per_document:
        raise DomainValidationError(
            f"The document is too large: {len(chunks)} chunks "
            f"(at most {settings.rag_max_chunks_per_document})"
        )
    return chunks
