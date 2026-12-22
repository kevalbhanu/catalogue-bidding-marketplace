"""Provider registry. Adding a vendor means one module plus one line here; nothing in
the RAG, validation or (Phase 7) agent code changes.

Clients are cached per process (one Gemini client, reused by every request). Tests and
alternative deployments replace them with FastAPI dependency overrides.
"""

from collections.abc import Callable
from functools import lru_cache
from typing import Any

from app.ai.errors import AIConfigurationError
from app.ai.providers.base import ChatProvider, EmbeddingProvider
from app.ai.providers.gemini import GeminiChatProvider, GeminiEmbeddingProvider
from app.core.config import Settings, get_settings

CHAT_PROVIDERS: dict[str, Callable[[Settings], ChatProvider]] = {
    "gemini": GeminiChatProvider,
}
EMBEDDING_PROVIDERS: dict[str, Callable[[Settings], EmbeddingProvider]] = {
    "gemini": GeminiEmbeddingProvider,
}


def _build(
    registry: dict[str, Callable[[Settings], Any]],
    name: str,
    kind: str,
    settings: Settings,
) -> Any:
    try:
        return registry[name.lower()](settings)
    except KeyError:
        raise AIConfigurationError(f"Unsupported {kind} provider: {name}") from None


@lru_cache
def _chat() -> ChatProvider:
    settings = get_settings()
    return _build(CHAT_PROVIDERS, settings.llm_provider, "chat", settings)


@lru_cache
def _embeddings() -> EmbeddingProvider:
    settings = get_settings()
    return _build(
        EMBEDDING_PROVIDERS, settings.embedding_provider, "embedding", settings
    )


def get_chat_provider() -> ChatProvider:
    return _chat()


def get_embedding_provider() -> EmbeddingProvider:
    return _embeddings()


def is_configured(settings: Settings) -> bool:
    return bool(settings.gemini_api_key.get_secret_value().strip())
