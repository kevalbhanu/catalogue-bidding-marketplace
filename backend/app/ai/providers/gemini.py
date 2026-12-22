"""Gemini through the official LangChain integration (langchain-google-genai).

This is the only module that imports the vendor package. Clients are built lazily,
once, and reused; a missing key surfaces as AIConfigurationError on first use rather
than at import or start-up, so the application runs without AI configured.
"""

from collections.abc import Sequence
from typing import Any

from langchain_core.messages import BaseMessage

from app.ai.errors import AIConfigurationError, AIResponseError
from app.ai.providers.base import T
from app.ai.providers.resilience import call_with_retry
from app.core.config import Settings

DEFAULT_CHAT_MODEL = "gemini-3.5-flash-lite"
DEFAULT_EMBEDDING_MODEL = "gemini-embedding-001"


def _api_key(settings: Settings) -> str:
    key = settings.gemini_api_key.get_secret_value().strip()
    if not key:
        raise AIConfigurationError("GEMINI_API_KEY is not set")
    return key


class _Retrying:
    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    async def _call(self, what: str, operation: Any) -> Any:
        s = self._settings
        return await call_with_retry(
            operation,
            what=what,
            timeout=s.ai_timeout_seconds,
            retries=s.ai_max_retries,
            base_delay=s.ai_retry_base_delay_seconds,
        )


class GeminiChatProvider(_Retrying):
    name = "gemini"

    def __init__(self, settings: Settings) -> None:
        super().__init__(settings)
        self.model_name = settings.llm_model or DEFAULT_CHAT_MODEL
        self._client: Any = None

    def _model(self) -> Any:
        if self._client is None:
            from langchain_google_genai import ChatGoogleGenerativeAI

            s = self._settings
            self._client = ChatGoogleGenerativeAI(
                model=self.model_name,
                google_api_key=_api_key(s),
                temperature=s.llm_temperature,
                max_output_tokens=s.llm_max_output_tokens,  # caps token spend per call
                timeout=s.ai_timeout_seconds,
                max_retries=0,  # retries are ours, so they stay bounded and logged
            )
        return self._client

    async def generate(self, messages: Sequence[BaseMessage]) -> str:
        model = self._model()
        reply = await self._call("chat", lambda: model.ainvoke(list(messages)))
        text = reply.text  # a property (str) in langchain-core 1.x
        if not isinstance(text, str) or not text.strip():
            raise AIResponseError("The model returned an empty answer")
        return text

    async def generate_structured(
        self, messages: Sequence[BaseMessage], schema: type[T]
    ) -> T:
        structured = self._model().with_structured_output(schema)
        result = await self._call(
            "chat-structured", lambda: structured.ainvoke(list(messages))
        )
        if result is None:
            raise AIResponseError("The model returned no structured answer")
        try:
            return (
                result if isinstance(result, schema) else schema.model_validate(result)
            )
        except ValueError:
            raise AIResponseError(
                "The model answer did not match the expected format"
            ) from None


class GeminiEmbeddingProvider(_Retrying):
    name = "gemini"

    def __init__(self, settings: Settings) -> None:
        super().__init__(settings)
        self.model_name = settings.embedding_model or DEFAULT_EMBEDDING_MODEL
        self.dimensions = settings.embedding_dimensions
        self._client: Any = None

    def _embeddings(self) -> Any:
        if self._client is None:
            from langchain_google_genai import GoogleGenerativeAIEmbeddings

            self._client = GoogleGenerativeAIEmbeddings(
                model=self.model_name,
                google_api_key=_api_key(self._settings),
                output_dimensionality=self.dimensions,
            )
        return self._client

    def _check(self, vectors: list[list[float]], expected: int) -> list[list[float]]:
        if len(vectors) != expected or any(len(v) != self.dimensions for v in vectors):
            raise AIResponseError("The embedding provider returned unexpected vectors")
        return vectors

    async def embed_documents(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        client = self._embeddings()
        batch = self._settings.embedding_batch_size
        vectors: list[list[float]] = []
        for start in range(0, len(texts), batch):
            part = texts[start : start + batch]
            vectors += await self._call(
                "embed-documents",
                lambda part=part: client.aembed_documents(
                    part,
                    task_type="RETRIEVAL_DOCUMENT",
                    output_dimensionality=self.dimensions,
                ),
            )
        return self._check(vectors, len(texts))

    async def embed_query(self, text: str) -> list[float]:
        client = self._embeddings()
        vector = await self._call(
            "embed-query",
            lambda: client.aembed_query(
                text, task_type="RETRIEVAL_QUERY", output_dimensionality=self.dimensions
            ),
        )
        return self._check([vector], 1)[0]
