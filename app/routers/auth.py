from __future__ import annotations

from datetime import datetime
from urllib.parse import quote, unquote

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.orm import Session

from app.config import RUNTIME_MODE
from app.database import get_db
from app.models.usuario import Usuario
from app.services.auth.passwords import verificar_senha
from app.templating import render_template

router = APIRouter(tags=["auth"])


def _destino_seguro(next_url: str | None) -> str:
    if not next_url:
        return "/"
    destino = unquote(next_url)
    if not destino.startswith("/") or destino.startswith("//"):
        return "/"
    if destino.startswith("/login"):
        return "/"
    return destino


@router.get("/login", response_class=HTMLResponse)
async def pagina_login(request: Request, next: str = "", erro: str = ""):
    if RUNTIME_MODE != "cloud":
        return RedirectResponse(url="/", status_code=303)
    if request.session.get("user_id"):
        return RedirectResponse(url=_destino_seguro(next), status_code=303)
    return render_template(
        request,
        "login.html",
        {"erro": erro, "next": next},
    )


@router.post("/auth/login")
async def autenticar(
    request: Request,
    login: str = Form(...),
    senha: str = Form(...),
    next: str = Form(""),
    db: Session = Depends(get_db),
):
    if RUNTIME_MODE != "cloud":
        return RedirectResponse(url="/", status_code=303)

    usuario = (
        db.query(Usuario)
        .filter(Usuario.login == login.strip(), Usuario.ativo.is_(True))
        .first()
    )
    if not usuario or not verificar_senha(senha, usuario.senha_hash):
        return RedirectResponse(
            url=f"/login?erro={quote('Login ou senha inválidos.')}&next={quote(next)}",
            status_code=303,
        )

    usuario.ultimo_acesso = datetime.utcnow()
    db.commit()

    request.session.clear()
    request.session["user_id"] = usuario.id
    request.session["user_login"] = usuario.login
    request.session["user_nome"] = usuario.nome
    request.session["user_admin"] = usuario.admin

    return RedirectResponse(url=_destino_seguro(next), status_code=303)


@router.post("/auth/logout")
async def sair(request: Request):
    request.session.clear()
    return RedirectResponse(url="/login", status_code=303)
