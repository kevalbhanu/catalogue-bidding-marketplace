"""Provider-neutral interfaces. Business code depends only on these, never on a vendor.

Chat generation and embeddings are separate abstractions because they are configured,
priced and swapped independently (a deployment may chat with one vendor and embed
with another). Both return plain Python values or Pydantic models.
"""

from collections.abc import Sequence
from typing import Protocol, TypeVar, runtime_checkable

from langchain_core.messages import BaseMessage
from pydantic import BaseModel

T = TypeVar("T", bound=BaseModel)


@runtime_checkable
class ChatProvider(Protocol):
    name: str
    model_name: str

    async def generate(self, messages: Sequence[BaseMessage]) -> str:
        """Free-text completion; raises AIResponseError if the answer is empty."""

    async def generate_structured(
        self, messages: Sequence[BaseMessage], schema: type[T]
    ) -> T:
        """A completion parsed and validated into `schema`."""


@runtime_checkable
class EmbeddingProvider(Protocol):
    name: str
    model_name: str
    dimensions: int

    async def embed_documents(self, texts: list[str]) -> list[list[float]]:
        """One vector of `dimensions` floats per text, in order."""

    async def embed_query(self, text: str) -> list[float]:
        """The vector for a search query."""
