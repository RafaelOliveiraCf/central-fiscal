"""Regras de elegibilidade para captura de notas fiscais."""

from __future__ import annotations

from sqlalchemy.orm import Session

from app.models.captura import TipoDocumento
from app.models.empresa import Empresa, STATUS_CERTIFICADO_VALIDO
from app.services.certificados.windows import obter_certificados_contador


def empresa_usa_rota_contador(empresa: Empresa) -> bool:
    return bool(empresa.usa_rota_contador or empresa.eh_panambi)


def empresa_usa_rota_nfe_contador(empresa: Empresa) -> bool:
    """RS/SC: NFe e NFC-e via certificado do contador (SEFAZ estadual)."""
    return (empresa.uf or "").upper() in ("RS", "SC")


def _tipos_set(tipos: list[str] | set[str]) -> set[str]:
    return set(tipos)


def captura_nfe_nacional_selecionada(tipos: list[str] | set[str]) -> bool:
    t = _tipos_set(tipos)
    return TipoDocumento.NFE_NACIONAL.value in t or TipoDocumento.NFE.value in t


def captura_nfe_rs_selecionada(tipos: list[str] | set[str]) -> bool:
    t = _tipos_set(tipos)
    return TipoDocumento.NFE_RS.value in t or TipoDocumento.NFE.value in t


def captura_nfe_sc_selecionada(tipos: list[str] | set[str]) -> bool:
    t = _tipos_set(tipos)
    return TipoDocumento.NFE_SC.value in t or TipoDocumento.NFE.value in t


def captura_nfe_contador_selecionada(tipos: list[str] | set[str]) -> bool:
    return captura_nfe_rs_selecionada(tipos) or captura_nfe_sc_selecionada(tipos)


def motivo_elegibilidade_captura(empresa: Empresa, db: Session | None = None) -> str | None:
    """
    Retorna o motivo de elegibilidade ou None se a empresa não pode ser consultada.

    Valores: 'certificado' | 'via_contador'
    """
    if empresa.certificado_status in STATUS_CERTIFICADO_VALIDO:
        return "certificado"
    if empresa_usa_rota_contador(empresa):
        return "via_contador"
    return None


def empresa_elegivel_captura(empresa: Empresa, db: Session | None = None) -> bool:
    return motivo_elegibilidade_captura(empresa, db) is not None


def listar_empresas_elegiveis(db: Session) -> list[dict]:
    """Empresas com certificado válido ou rota via contador (RS/SC/Panambi)."""
    contadores = obter_certificados_contador(db)
    tem_contador = bool(contadores)

    resultado: list[dict] = []
    empresas = (
        db.query(Empresa)
        .filter(Empresa.ativo.is_(True))
        .order_by(Empresa.razao_social)
        .all()
    )
    for empresa in empresas:
        motivo = motivo_elegibilidade_captura(empresa, db)
        if not motivo:
            continue
        if motivo == "via_contador":
            rotas = empresa.rotas_contador_label or "RS/SC"
            badge = f"Via contador ({rotas})"
            if not tem_contador:
                badge += " — cert. escritório pendente"
        else:
            badge = "Certificado vinculado"
            if empresa.nfe_nacional_aplicavel and not empresa.nfe_nacional_liberada:
                badge += " — NFe nacional bloqueada"
        resultado.append(
            {
                "id": empresa.id,
                "razao_social": empresa.razao_social,
                "cnpj": empresa.cnpj_formatado,
                "uf": (empresa.uf or "").upper(),
                "motivo": motivo,
                "badge": badge,
                "nfe_bloqueada": (
                    empresa.nfe_nacional_aplicavel and not empresa.nfe_nacional_liberada
                ),
                "nfe_status": empresa.rota_nacional_titulo,
            }
        )
    return resultado
