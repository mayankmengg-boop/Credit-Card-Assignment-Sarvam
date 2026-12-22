from starlette.requests import Request
from starlette.types import ASGIApp, Receive, Scope, Send

from app.core.errors import problem_response

_MUTATING = {"POST", "PUT", "PATCH", "DELETE"}
REQUIRED_HEADER_VALUE = "nivara-spa"


class CSRFMiddleware:
    """Mutating /api/v1 requests must carry X-Requested-With: nivara-spa, and Origin (if sent) must match.

    Combined with the SameSite=Lax session cookie this blocks cross-site form posts (docs/security.md).
    The internal API uses a header token instead, so it is not covered here.
    """

    def __init__(self, app: ASGIApp, allowed_origin: str) -> None:
        self.app = app
        self.allowed_origin = allowed_origin.rstrip("/")

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and scope["method"] in _MUTATING and scope["path"].startswith("/api/v1/"):
            request = Request(scope)
            origin = request.headers.get("origin")
            if request.headers.get("x-requested-with") != REQUIRED_HEADER_VALUE or (
                origin is not None and origin.rstrip("/") != self.allowed_origin
            ):
                response = problem_response(request, 403, "csrf_failed", "Cross-site request rejected.")
                await response(scope, receive, send)
                return
        await self.app(scope, receive, send)
