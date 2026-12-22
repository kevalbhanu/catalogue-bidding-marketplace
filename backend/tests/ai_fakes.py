"""Deterministic stand-ins for the AI providers. No network, no keys."""

import hashlib
import math
import re
from collections.abc import Callable, Sequence

from langchain_core.messages import BaseMessage

from app.ai.errors import AITransientError

DIMS = 768


def embed_text(text: str) -> list[float]:
    """Bag-of-words hashing: texts sharing words have a high cosine similarity."""
    vector = [0.0] * DIMS
    for word in re.findall(r"[a-z0-9]+", text.lower()):
        vector[int(hashlib.md5(word.encode()).hexdigest(), 16) % DIMS] += 1.0
    norm = math.sqrt(sum(v * v for v in vector)) or 1.0
    return [v / norm for v in vector]


class FakeEmbedder:
    name = "fake"
    model_name = "fake-embed-1"
    dimensions = DIMS

    def __init__(self, fail_with: Exception | None = None) -> None:
        self.fail_with = fail_with
        self.document_calls = 0
        self.query_calls = 0

    async def embed_documents(self, texts: list[str]) -> list[list[float]]:
        self.document_calls += 1
        if self.fail_with:
            raise self.fail_with
        return [embed_text(t) for t in texts]

    async def embed_query(self, text: str) -> list[float]:
        self.query_calls += 1
        if self.fail_with:
            raise self.fail_with
        return embed_text(text)


class FakeChat:
    """Returns whatever `responder(messages, schema)` produces."""

    name = "fake"
    model_name = "fake-chat-1"

    def __init__(
        self, responder: Callable[[Sequence[BaseMessage], type], object]
    ) -> None:
        self.responder = responder
        self.calls: list[Sequence[BaseMessage]] = []

    async def generate(self, messages: Sequence[BaseMessage]) -> str:
        self.calls.append(messages)
        return str(self.responder(messages, str))

    async def generate_structured(self, messages: Sequence[BaseMessage], schema: type):
        self.calls.append(messages)
        return self.responder(messages, schema)


class Flaky:
    """Callable that fails `times` times with a transient error, then succeeds."""

    def __init__(self, times: int, error: Exception | None = None) -> None:
        self.times, self.calls = times, 0
        self.error = error or AITransientError()

    async def __call__(self) -> str:
        self.calls += 1
        if self.calls <= self.times:
            raise self.error
        return "ok"
