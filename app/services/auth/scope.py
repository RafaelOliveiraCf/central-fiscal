"""Escopo de dados por usuário logado (multi-tenant)."""

from __future__ import annotations

from contextvars import ContextVar, Token

from sqlalchemy.orm import Query, Session

from app.models.certificado import CertificadoCache
from app.models.configuracao import ConfiguracaoPanambi
from app.models.empresa import Empresa

_usuario_id: ContextVar[int | None] = ContextVar("usuario_id", default=None)


def set_usuario_id(usuario_id: int | None) -> Token:
    return _usuario_id.set(usuario_id)


def reset_usuario_id(token: Token) -> None:
    _usuario_id.reset(token)


def get_usuario_id() -> int | None:
    return _usuario_id.get()


def empresas_query(db: Session, *, ativo: bool | None = True) -> Query:
    q = db.query(Empresa)
    uid = get_usuario_id()
    if uid is not None:
        q = q.filter(Empresa.usuario_id == uid)
    if ativo is not None:
        q = q.filter(Empresa.ativo.is_(ativo))
    return q


def obter_empresa(db: Session, empresa_id: int, *, ativo: bool | None = True) -> Empresa | None:
    return empresas_query(db, ativo=ativo).filter(Empresa.id == empresa_id).first()


def certificados_cache_query(db: Session) -> Query:
    q = db.query(CertificadoCache)
    uid = get_usuario_id()
    if uid is not None:
        q = q.filter(CertificadoCache.usuario_id == uid)
    return q


def exigir_usuario_id() -> int:
    uid = get_usuario_id()
    if uid is None:
        raise ValueError("Usuário não identificado na requisição.")
    return uid


def ids_empresas_usuario(db: Session, *, ativo: bool | None = True) -> list[int]:
    return [e.id for e in empresas_query(db, ativo=ativo).all()]


def configuracao_panambi_usuario(db: Session) -> ConfiguracaoPanambi | None:
    uid = get_usuario_id()
    if uid is None:
        return None
    return db.query(ConfiguracaoPanambi).filter_by(usuario_id=uid).first()
