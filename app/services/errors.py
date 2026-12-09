"""Domain errors raised by services; routers turn them into friendly HTTP responses.

Every error carries a short machine-readable `code` (used by the public API) and a
plain-English `message` (shown to staff and to the WhatsApp agent's users).
"""


class ServiceError(Exception):
    status_code = 400
    code = "bad_request"

    def __init__(self, message: str, *, code: str | None = None, **extra):
        super().__init__(message)
        self.message = message
        if code:
            self.code = code
        self.extra = extra


class NotFound(ServiceError):
    status_code = 404
    code = "not_found"


class Conflict(ServiceError):
    status_code = 409
    code = "conflict"
