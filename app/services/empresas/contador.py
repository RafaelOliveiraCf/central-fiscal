"""Vínculo empresa ↔ certificado do contador (RS/SC)."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from typing import Any, TypeVar

from sqlalchemy.orm import Session

from app.models.empresa import Empresa
from app.services.auth.scope import certificados_cache_query, empresas_query
from app.services.captura.dist_contador import ContadorNaoAutorizadoError
from app.services.certificados.mtls import CertificadoMtlsError
from app.services.certificados.windows import (
    CertificadoInfo,
    obter_certificados_contador,
)
from app.utils.datetime_utc import ensure_utc, utc_min
from app.utils.formatadores import extrair_nome_certificado

T = TypeVar("T")


def empresa_usa_contador(empresa: Empresa) -> bool:
    return (empresa.uf or "").upper() in ("RS", "SC")


def listar_contadores_empresa(db: Session, empresa: Empresa) -> list[CertificadoInfo]:
    """Contadores a tentar: vínculo salvo primeiro, depois demais por validade."""
    todos = obter_certificados_contador(db)
    if not todos:
        return []

    preferido = empresa.contador_thumbprint
    ordenados: list[CertificadoInfo] = []
    restantes = list(todos)

    if preferido:
        pref = next((c for c in restantes if c.thumbprint == preferido), None)
        if pref:
            ordenados.append(pref)
            restantes = [c for c in restantes if c.thumbprint != preferido]

    restantes.sort(
        key=lambda c: ensure_utc(c.valido_ate) or utc_min(),
        reverse=True,
    )
    ordenados.extend(restantes)
    return ordenados


def nome_contador_por_thumbprint(db: Session, thumbprint: str | None) -> str | None:
    if not thumbprint:
        return None
    for cert in obter_certificados_contador(db):
        if cert.thumbprint == thumbprint:
            return extrair_nome_certificado(cert.subject)
    cache = certificados_cache_query(db).filter_by(thumbprint=thumbprint).first()
    if cache:
        return extrair_nome_certificado(cache.subject)
    return None


def rotulo_contador_empresa(db: Session, empresa: Empresa) -> str:
    if not empresa_usa_contador(empresa):
        return "—"
    nome = nome_contador_por_thumbprint(db, empresa.contador_thumbprint)
    if nome:
        return nome
    contadores = obter_certificados_contador(db)
    if not contadores:
        return "Sem contador"
    return "Automático"


def persistir_vinculo_contador(
    db: Session,
    empresa: Empresa,
    thumbprint: str,
) -> None:
    if empresa.contador_thumbprint == thumbprint:
        return
    empresa.contador_thumbprint = thumbprint
    db.commit()


def definir_contador_empresas(
    db: Session,
    empresa_ids: list[int],
    thumbprint: str | None,
) -> tuple[int, str]:
    """Define ou limpa o contador de uma ou mais empresas."""
    if thumbprint:
        contadores = {c.thumbprint for c in obter_certificados_contador(db)}
        if thumbprint not in contadores:
            return 0, "Certificado selecionado não está marcado como contador."

    empresas = (
        empresas_query(db)
        .filter(Empresa.id.in_(empresa_ids))
        .all()
    )
    if not empresas:
        return 0, "Nenhuma empresa encontrada."

    for empresa in empresas:
        empresa.contador_thumbprint = thumbprint or None
    db.commit()

    nome = nome_contador_por_thumbprint(db, thumbprint) if thumbprint else "Automático"
    qtd = len(empresas)
    if qtd == 1:
        return qtd, f"Contador definido: {nome}."
    return qtd, f"Contador de {qtd} empresas alterado para: {nome}."


def executar_com_fallback_contador(
    db: Session,
    empresa: Empresa,
    capturar_fn: Callable[..., T],
    competencia: str,
    chaves_existentes: set[str],
    **kwargs: Any,
) -> T:
    """
    Tenta captura com cada contador até um ser aceito pela SEFAZ.
    Persiste o vínculo quando a captura conclui sem erro 8002.
    """
    contadores = listar_contadores_empresa(db, empresa)
    if not contadores:
        raise CertificadoMtlsError("Certificado do contador não configurado.")

    ultimo_erro: ContadorNaoAutorizadoError | None = None
    for cert in contadores:
        try:
            resultado = capturar_fn(
                db,
                empresa,
                competencia,
                cert.thumbprint,
                chaves_existentes,
                **kwargs,
            )
            persistir_vinculo_contador(db, empresa, cert.thumbprint)
            return resultado
        except ContadorNaoAutorizadoError as exc:
            ultimo_erro = exc
            continue

    if ultimo_erro:
        raise ultimo_erro
    raise CertificadoMtlsError("Nenhum contador autorizado para esta empresa na SEFAZ.")
