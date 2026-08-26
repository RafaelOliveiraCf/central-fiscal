from __future__ import annotations

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from app.config import RUNTIME_MODE
from app.services.auth.scope import reset_usuario_id, set_usuario_id


class UsuarioContextMiddleware(BaseHTTPMiddleware):
    """Define o usuário ativo para filtrar empresas, KPIs e certificados."""

    async def dispatch(self, request: Request, call_next) -> Response:
        usuario_id: int | None = None

        if RUNTIME_MODE == "cloud":
            raw = request.session.get("user_id")
            if raw is not None:
                try:
                    usuario_id = int(raw)
                except (TypeError, ValueError):
                    usuario_id = None
        elif RUNTIME_MODE == "agent":
            path = request.url.path
            if path == "/local/health":
                pass
            elif path.startswith("/local"):
                header = request.headers.get("x-usuario-id", "").strip()
                if not header.isdigit():
                    header = request.query_params.get("x-usuario-id", "").strip()
                if not header.isdigit():
                    return JSONResponse(
                        status_code=401,
                        content={
                            "detail": "Requisição sem usuário. Faça login no site na nuvem.",
                        },
                    )
                usuario_id = int(header)

        token = set_usuario_id(usuario_id)
        try:
            return await call_next(request)
        finally:
            reset_usuario_id(token)
