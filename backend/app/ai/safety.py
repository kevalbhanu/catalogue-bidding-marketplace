"""Input hygiene and prompt-injection safeguards.

Everything that reaches a prompt from outside the code base (user questions and
retrieved documents) is untrusted data. The measures here reduce risk; they do not
eliminate it, and no check in this module is a security boundary. The real boundary
is that model output never triggers actions: authorization and business rules stay in
the backend, and Phase 7 tools must be authorised server-side like any API call.
"""

import re

from app.core.errors import DomainValidationError

_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
# Tags used by our own prompt layout: a document must not be able to close them.
_PROMPT_TAGS = re.compile(
    r"</?\s*(?:documents?|question|context|system|instructions?|assistant)\b[^>]*>",
    re.IGNORECASE,
)
_INJECTION_PATTERNS: dict[str, re.Pattern[str]] = {
    "override-instructions": re.compile(
        r"\b(?:ignore|disregard|forget|override)\b.{0,40}\b(?:previous|prior|above|earlier|all|any|your)\b.{0,40}\b(?:instructions?|rules?|prompts?)\b",
        re.IGNORECASE | re.DOTALL,
    ),
    "reveal-prompt": re.compile(
        r"\b(?:reveal|print|show|repeat|leak)\b.{0,40}\b(?:system prompt|instructions|api key|secret|password)\b",
        re.IGNORECASE | re.DOTALL,
    ),
    "role-hijack": re.compile(
        r"\b(?:you are now|act as|pretend to be|from now on you)\b", re.IGNORECASE
    ),
    "chat-markup": re.compile(
        r"<\|[a-z_]+\|>|\[/?INST\]|###\s*(?:system|instruction)", re.IGNORECASE
    ),
}


def clean_text(text: str) -> str:
    """Normalise newlines and drop control characters (keeps tabs and newlines)."""
    return _CONTROL.sub("", text.replace("\r\n", "\n").replace("\r", "\n"))


def validate_query(text: str, max_chars: int) -> str:
    """A user question or search query: required, bounded, plain text."""
    cleaned = clean_text(text).strip()
    if not cleaned:
        raise DomainValidationError("The question must not be empty")
    if len(cleaned) > max_chars:
        raise DomainValidationError(
            f"The question must be at most {max_chars} characters"
        )
    return cleaned


def neutralise(text: str) -> str:
    """Remove markup that could imitate the prompt's own structure."""
    return _PROMPT_TAGS.sub("[tag removed]", clean_text(text))


def scan_for_injection(text: str) -> list[str]:
    """Names of suspicious patterns found. Heuristic: used for logging and for warning
    an administrator, never to declare content safe."""
    return [
        name for name, pattern in _INJECTION_PATTERNS.items() if pattern.search(text)
    ]
