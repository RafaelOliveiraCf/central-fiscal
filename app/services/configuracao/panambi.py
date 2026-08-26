"""Credenciais Panambi — banco local com fallback opcional ao .env."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from sqlalchemy.orm import Session

from app.config import (
    NFSE_PANAMBI_CADASTRO,
    NFSE_PANAMBI_ENDPOINT,
    NFSE_PANAMBI_PASSWORD,
    NFSE_PANAMBI_SERIE,
    NFSE_PANAMBI_USERNAME,
)
from app.models.configuracao import ConfiguracaoPanambi
from app.services.auth.scope import configuracao_panambi_usuario, get_usuario_id


@dataclass
class CredenciaisPanambi:
    username: str
    password: str
    cadastro: str
    serie: str
    endpoint: str
    fonte: str  # interface | env


def _registro(db: Session) -> ConfiguracaoPanambi | None:
    return configuracao_panambi_usuario(db)


def obter_configuracao_panambi(db: Session) -> ConfiguracaoPanambi | None:
    return _registro(db)


def panambi_configurado(db: Session) -> bool:
    reg = _registro(db)
    if reg and reg.username and reg.password:
        return True
    return bool(NFSE_PANAMBI_USERNAME and NFSE_PANAMBI_PASSWORD)


def obter_credenciais_panambi(db: Session) -> CredenciaisPanambi:
    reg = _registro(db)
    if reg and reg.username and reg.password:
        return CredenciaisPanambi(
            username=reg.username.strip(),
            password=reg.password,
            cadastro=(reg.cadastro or "").strip(),
            serie=(reg.serie or "1").strip() or "1",
            endpoint=NFSE_PANAMBI_ENDPOINT,
            fonte="interface",
        )
    return CredenciaisPanambi(
        username=NFSE_PANAMBI_USERNAME.strip(),
        password=NFSE_PANAMBI_PASSWORD,
        cadastro=NFSE_PANAMBI_CADASTRO.strip(),
        serie=NFSE_PANAMBI_SERIE.strip() or "1",
        endpoint=NFSE_PANAMBI_ENDPOINT,
        fonte="env",
    )


def salvar_credenciais_panambi(
    db: Session,
    *,
    username: str,
    password: str,
    cadastro: str = "",
    serie: str = "1",
) -> None:
    reg = _registro(db)
    if not reg:
        uid = get_usuario_id()
        if uid is None:
            raise ValueError("Usuário não identificado para salvar credenciais Panambi.")
        reg = ConfiguracaoPanambi(usuario_id=uid)
        db.add(reg)
    reg.username = (username or "").strip()
    senha = (password or "").strip()
    if senha:
        reg.password = senha
    reg.cadastro = (cadastro or "").strip()
    reg.serie = (serie or "1").strip() or "1"
    reg.atualizado_em = datetime.utcnow()
    db.commit()
