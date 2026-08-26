"""Sincronização de NSU NFe nacional no cadastro da empresa."""

from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy.orm import Session

from app.config import NFE_NACIONAL_COOLDOWN_SEG
from app.models.empresa import Empresa
from app.utils.datetime_utc import ensure_utc, utcnow


def empresa_nfe_nacional_liberada(empresa: Empresa) -> bool:
    """Atalho para uso no engine — delega à propriedade do modelo."""
    return empresa.nfe_nacional_liberada


def agendar_bloqueio_consumo_indevido(db: Session, empresa: Empresa) -> None:
    """Registra bloqueio SEFAZ (cStat 656) na rota NFe nacional."""
    agora = utcnow()
    ate = agora + timedelta(seconds=NFE_NACIONAL_COOLDOWN_SEG)
    liberada = ensure_utc(empresa.nfe_nacional_liberada_em)
    if liberada is None or liberada < ate:
        empresa.nfe_nacional_liberada_em = ate
    db.commit()
    db.refresh(empresa)


def mensagem_aguardando_nfe_nacional(empresa: Empresa) -> str:
    if empresa.nfe_nacional_liberada_em:
        hora = empresa.nfe_nacional_liberada_em.strftime("%d/%m/%Y %H:%M")
        minutos = NFE_NACIONAL_COOLDOWN_SEG // 60
        return (
            f"NFe nacional bloqueada pela SEFAZ (consumo indevido) até {hora} — "
            f"aguarde cerca de {minutos} min antes de nova consulta."
        )
    return "NFe nacional aguardando sincronização de NSU no cadastro."


def _marcar_aguardando_liberacao(db: Session, empresa: Empresa) -> None:
    agora = utcnow()
    empresa.nfe_nacional_sync_em = agora
    empresa.nfe_nacional_liberada_em = agora + timedelta(seconds=NFE_NACIONAL_COOLDOWN_SEG)
    db.commit()
    db.refresh(empresa)


def sincronizar_ao_cadastrar(db: Session, empresa: Empresa) -> str:
    """
    Executa sync de NSU na SEFAZ e agenda liberação da rota nacional.

    Chamado no cadastro manual e em lote (empresas novas ou reativadas).
    """
    from app.services.captura.nfe_nacional import sincronizar_nsu_cadastro

    if not empresa.nfe_nacional_aplicavel:
        return "sem certificado e-CNPJ — rota nacional não aplicável"

    ok, detalhe = sincronizar_nsu_cadastro(db, empresa)
    if not ok and "656" in detalhe:
        agendar_bloqueio_consumo_indevido(db, empresa)
        empresa.nfe_nacional_sync_em = utcnow()
        db.commit()
        return (
            f"NSU atualizado; NFe nacional bloqueada pela SEFAZ (consumo indevido). ({detalhe})"
        )
    _marcar_aguardando_liberacao(db, empresa)

    if ok:
        return f"NSU sincronizado. NFe nacional liberada em {NFE_NACIONAL_COOLDOWN_SEG // 60} min. ({detalhe})"
    return (
        f"NSU atualizado com ressalva ({detalhe}). "
        f"NFe nacional liberada em {NFE_NACIONAL_COOLDOWN_SEG // 60} min."
    )
