class DomainError(Exception):
    """Business-rule failure raised by services; main.py maps it to a JSON error.

    Responses keep the existing `{"detail": "<message>"}` shape used by the auth routes.
    """

    status_code = 400

    def __init__(self, detail: str, **extra: str) -> None:
        super().__init__(detail)
        self.detail = detail
        self.extra = extra  # extra JSON string fields returned beside `detail`


class ForbiddenError(DomainError):
    status_code = 403


class NotFoundError(DomainError):
    status_code = 404


class ConflictError(DomainError):
    status_code = 409


class DomainValidationError(DomainError):
    status_code = 422


class PayloadTooLargeError(DomainError):
    status_code = 413


class UnsupportedMediaError(DomainError):
    status_code = 415
