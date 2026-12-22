"""AI errors. Provider-specific exceptions are translated into these at the boundary,
so services and routers never import a vendor SDK."""

from app.core.errors import DomainError


class AIError(DomainError):
    status_code = 502
    default_detail = "The AI service failed"

    def __init__(self, detail: str | None = None, **extra: object) -> None:
        super().__init__(detail or self.default_detail, **extra)


class AIConfigurationError(AIError):
    status_code = 503
    default_detail = "The AI provider is not configured"


class AITransientError(AIError):
    """Timeouts, rate limits and 5xx answers: worth a bounded retry."""

    status_code = 503
    default_detail = "The AI provider is temporarily unavailable"


class AIPermanentError(AIError):
    """Authentication, permission and bad-request answers: retrying cannot help."""

    status_code = 502
    default_detail = "The AI provider rejected the request"


class AIResponseError(AIError):
    """The model answered, but not with something usable."""

    status_code = 502
    default_detail = "The AI provider returned an invalid response"
