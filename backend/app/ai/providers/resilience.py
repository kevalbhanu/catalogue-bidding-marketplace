"""Timeouts, bounded retries with backoff, and translation of vendor errors.

Only transient failures (timeouts, rate limits, 5xx, network) are retried. Bad
requests, authentication failures and unusable answers fail immediately. Error text
from vendors is never copied into our errors or logs: it can echo request details.
"""

import asyncio
import logging
import random
import time
from collections.abc import Awaitable, Callable

from app.ai.errors import (
    AIConfigurationError,
    AIError,
    AIPermanentError,
    AIResponseError,
    AITransientError,
)

logger = logging.getLogger("app.ai")

_sleep = asyncio.sleep  # replaced in tests so retries do not wait


def classify(exc: BaseException) -> AIError:
    if isinstance(exc, AIError):
        return exc
    if isinstance(exc, TimeoutError | ConnectionError | OSError):
        return AITransientError()
    status = getattr(exc, "code", None)
    if not isinstance(status, int):
        status = getattr(exc, "status_code", None)
    if status == 404 or type(exc).__name__ == "GoogleModelNotFoundError":
        # A retired or misspelt model name is a settings problem, not a provider outage.
        return AIConfigurationError(
            "The configured AI model was not found or is no longer available; "
            "check LLM_MODEL / EMBEDDING_MODEL"
        )
    if isinstance(status, int):
        if status in (408, 429) or status >= 500:
            return AITransientError()
        return AIPermanentError()
    name = type(exc).__name__
    if name in {"OutputParserException", "ValidationError", "JSONDecodeError"}:
        return AIResponseError()
    if "Timeout" in name or "Connect" in name or "Transport" in name:
        return AITransientError()
    return AIPermanentError()


async def call_with_retry[T](
    operation: Callable[[], Awaitable[T]],
    *,
    what: str,
    timeout: float,
    retries: int,
    base_delay: float,
) -> T:
    attempt = 0
    while True:
        started = time.perf_counter()
        try:
            result = await asyncio.wait_for(operation(), timeout)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - translated below
            error = classify(exc)
            elapsed = int((time.perf_counter() - started) * 1000)
            retryable = isinstance(error, AITransientError) and attempt < retries
            logger.warning(
                "ai call failed what=%s kind=%s cause=%s ms=%d attempt=%d retry=%s",
                what,
                type(error).__name__,
                type(exc).__name__,
                elapsed,
                attempt + 1,
                retryable,
            )
            if not retryable:
                raise error from None
            await _sleep(base_delay * (2**attempt) * (0.5 + random.random()))
            attempt += 1
            continue
        logger.info(
            "ai call ok what=%s ms=%d attempts=%d",
            what,
            int((time.perf_counter() - started) * 1000),
            attempt + 1,
        )
        return result
