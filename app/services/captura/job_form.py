"""Lógica compartilhada para iniciar captura a partir de formulário HTTP."""

from __future__ import annotations

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.models.captura import CapturaJob, TipoDocumento
from app.services.captura.engine import engine
from app.services.empresas.captura import listar_empresas_elegiveis
from app.services.sistema.validacoes import validar_inicio_captura


def montar_tipos_captura(
    *,
    tipos_nfse: str = "",
    tipos_nfse_panambi: str = "",
    tipos_nfe_nacional: str = "",
    tipos_nfe_rs: str = "",
    tipos_nfe_sc: str = "",
    tipos_cte: str = "",
) -> list[str]:
    tipos: list[str] = []
    if tipos_nfse:
        tipos.append(TipoDocumento.NFSE.value)
    if tipos_nfse_panambi:
        tipos.append(TipoDocumento.NFSE_PANAMBI.value)
    if tipos_nfe_nacional:
        tipos.append(TipoDocumento.NFE_NACIONAL.value)
    if tipos_nfe_rs:
        tipos.append(TipoDocumento.NFE_RS.value)
    if tipos_nfe_sc:
        tipos.append(TipoDocumento.NFE_SC.value)
    if tipos_cte:
        tipos.append(TipoDocumento.CTE.value)
    return tipos


def iniciar_captura_de_form(
    db: Session,
    *,
    competencia: str,
    tipos_nfse: str = "",
    tipos_nfse_panambi: str = "",
    tipos_nfe_nacional: str = "",
    tipos_nfe_rs: str = "",
    tipos_nfe_sc: str = "",
    tipos_cte: str = "",
    empresa_ids: list[int],
) -> tuple[CapturaJob, list[str]]:
    tipos = montar_tipos_captura(
        tipos_nfse=tipos_nfse,
        tipos_nfse_panambi=tipos_nfse_panambi,
        tipos_nfe_nacional=tipos_nfe_nacional,
        tipos_nfe_rs=tipos_nfe_rs,
        tipos_nfe_sc=tipos_nfe_sc,
        tipos_cte=tipos_cte,
    )
    competencia = competencia.strip()

    erros, avisos = validar_inicio_captura(
        db,
        competencia=competencia,
        tipos=tipos,
        empresa_ids=empresa_ids,
    )
    if erros:
        raise ValueError("\n".join(erros))

    elegiveis = {e["id"] for e in listar_empresas_elegiveis(db)}
    invalidas = [eid for eid in empresa_ids if eid not in elegiveis]
    if invalidas:
        raise HTTPException(
            status_code=400,
            detail="Uma ou mais empresas selecionadas não são elegíveis para captura.",
        )

    job = engine.iniciar(db, competencia, tipos, empresa_ids=empresa_ids)
    return job, avisos
