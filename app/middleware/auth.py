from __future__ import annotations

from urllib.parse import quote

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import RedirectResponse, Response

from app.config import RUNTIME_MODE

_PUBLIC_PREFIXES = ("/static/",)
_PUBLIC_EXACT = {"/login", "/auth/login", "/favicon.ico", "/health"}


class RequireAuthMiddleware(BaseHTTPMiddleware):
    """Exige sessão autenticada no modo cloud (Render)."""

    async def dispatch(self, request: Request, call_next) -> Response:
        if RUNTIME_MODE != "cloud":
            return await call_next(request)

        path = request.url.path
        if path in _PUBLIC_EXACT or any(path.startswith(p) for p in _PUBLIC_PREFIXES):
            return await call_next(request)

        if request.session.get("user_id"):
            return await call_next(request)

        destino = quote(path, safe="/")
        return RedirectResponse(url=f"/login?next={destino}", status_code=303)
