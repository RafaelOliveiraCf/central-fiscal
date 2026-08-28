"""Leitura de certificados do repositório Windows e vínculo automático por CNPJ."""

import json
import re
import subprocess
import sys
import time
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy.orm import Session

from app.models.certificado import CertificadoCache
from app.models.empresa import Empresa, StatusCertificado, limpar_cnpj
from app.services.auth.scope import certificados_cache_query, empresas_query, get_usuario_id
from app.utils.datetime_utc import ensure_utc, utc_min, utcnow

_CACHE_CERTS: list["CertificadoInfo"] | None = None
_CACHE_TIMESTAMP: float = 0
_CACHE_TTL_SECONDS = 120


@dataclass
class CertificadoInfo:
    thumbprint: str
    subject: str
    cnpj_cpf: str | None
    tipo: str
    papel: str
    e_contador: bool
    valido_de: datetime | None
    valido_ate: datetime | None
    vencido: bool


PAPEL_LABELS = {
    "empresa": "Empresa",
    "contador": "Contador",
    "pessoa_fisica": "Pessoa física",
    "outro": "Outro",
}

_SUBJECT_MAX_LEN = 500
_TIPO_MAX_LEN = 20


def _sanitizar_subject(subject: str) -> str:
    texto = (subject or "").encode("utf-8", errors="replace").decode("utf-8")
    return texto[:_SUBJECT_MAX_LEN]


def _sanitizar_tipo(tipo: str) -> str:
    return (tipo or "outro")[:_TIPO_MAX_LEN]

MAX_CERTIFICADOS_CONTADOR = 2


def _papel_automatico(cert: "CertificadoInfo") -> str:
    if cert.tipo == "cnpj":
        return "empresa"
    if cert.tipo == "cpf":
        return "pessoa_fisica"
    return "outro"


def _extrair_cnpj_cpf(subject: str) -> tuple[str | None, str]:
    if not subject:
        return None, "desconhecido"

    match = re.search(r":(\d{11,14})", subject)
    if match:
        doc = match.group(1)
        if len(doc) == 14:
            return doc, "cnpj"
        if len(doc) == 11:
            return doc, "cpf"

    cnpj_match = re.search(r"(\d{14})", subject)
    if cnpj_match:
        return cnpj_match.group(1), "cnpj"

    cpf_match = re.search(r"(\d{11})", subject)
    if cpf_match:
        return cpf_match.group(1), "cpf"

    return None, "desconhecido"


def _parse_datetime(value: str | None) -> datetime | None:
    if not value:
        return None
    for fmt in ("%d/%m/%Y %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%d/%m/%Y"):
        try:
            return datetime.strptime(value.split(".")[0], fmt)
        except ValueError:
            continue
    return None


def _listar_via_powershell() -> list[CertificadoInfo]:
    script = """
    Get-ChildItem Cert:\\CurrentUser\\My | ForEach-Object {
        [PSCustomObject]@{
            Subject = $_.Subject
            Thumbprint = $_.Thumbprint
            NotBefore = $_.NotBefore.ToString('dd/MM/yyyy HH:mm:ss')
            NotAfter = $_.NotAfter.ToString('dd/MM/yyyy HH:mm:ss')
        }
    } | ConvertTo-Json -Compress
    """
    result = subprocess.run(
        ["powershell", "-NoProfile", "-Command", script],
        capture_output=True,
        text=True,
        timeout=30,
        creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
    )
    if result.returncode != 0 or not result.stdout.strip():
        return []

    raw = json.loads(result.stdout)
    if isinstance(raw, dict):
        raw = [raw]

    certificados: list[CertificadoInfo] = []
    agora = utcnow()

    for item in raw:
        subject = item.get("Subject", "")
        thumbprint = (item.get("Thumbprint") or "").replace(" ", "").upper()
        valido_de = _parse_datetime(item.get("NotBefore"))
        valido_ate = _parse_datetime(item.get("NotAfter"))
        vencido = bool(valido_ate and ensure_utc(valido_ate) < agora)
        cnpj_cpf, tipo = _extrair_cnpj_cpf(subject)

        if not thumbprint:
            continue

        certificados.append(
            CertificadoInfo(
                thumbprint=thumbprint,
                subject=subject,
                cnpj_cpf=cnpj_cpf,
                tipo=tipo,
                papel="empresa",
                e_contador=False,
                valido_de=valido_de,
                valido_ate=valido_ate,
                vencido=vencido,
            )
        )

    return certificados


def listar_certificados(force_refresh: bool = False) -> list[CertificadoInfo]:
    global _CACHE_CERTS, _CACHE_TIMESTAMP

    if sys.platform != "win32":
        return []

    agora = time.time()
    if (
        not force_refresh
        and _CACHE_CERTS is not None
        and (agora - _CACHE_TIMESTAMP) < _CACHE_TTL_SECONDS
    ):
        return _CACHE_CERTS

    certs = _listar_via_powershell()

    vistos: dict[str, CertificadoInfo] = {}
    for c in certs:
        vistos[c.thumbprint] = c
    resultado = list(vistos.values())

    _CACHE_CERTS = resultado
    _CACHE_TIMESTAMP = agora
    return resultado


def listar_certificados_do_cache(db: Session) -> list[CertificadoInfo]:
    """Lista certificados já inventariados no banco — sem varrer o Windows."""
    caches = (
        certificados_cache_query(db)
        .order_by(CertificadoCache.subject)
        .all()
    )
    return [_cache_para_cert_info(c) for c in caches]


def stats_vinculo_empresas(db: Session) -> dict[str, int]:
    """Estatísticas de vínculo a partir das empresas — sem re-inventariar certificados."""
    stats = {"vinculados": 0, "nao_encontrados": 0, "vencidos": 0, "multiplos": 0}
    for empresa in empresas_query(db).all():
        status = empresa.certificado_status or StatusCertificado.NAO_ENCONTRADO.value
        if status == StatusCertificado.VINCULADO.value:
            stats["vinculados"] += 1
        elif status == StatusCertificado.NAO_ENCONTRADO.value:
            stats["nao_encontrados"] += 1
        elif status == StatusCertificado.VENCIDO.value:
            stats["vencidos"] += 1
        elif status == StatusCertificado.MULTIPLOS.value:
            stats["multiplos"] += 1
    return stats


def invalidar_cache_certificados():
    global _CACHE_CERTS, _CACHE_TIMESTAMP
    _CACHE_CERTS = None
    _CACHE_TIMESTAMP = 0


def sincronizar_certificados(db: Session, force_refresh: bool = False) -> list[CertificadoInfo]:
    certs = listar_certificados(force_refresh=force_refresh)
    uid = get_usuario_id()
    caches = {c.thumbprint: c for c in certificados_cache_query(db).all()}

    for cert in certs:
        cache = caches.get(cert.thumbprint)
        e_contador = bool(cache and cache.e_contador)

        if e_contador:
            cert.papel = "contador"
        else:
            cert.papel = _papel_automatico(cert)
        cert.e_contador = e_contador

        if cache:
            cache.subject = _sanitizar_subject(cert.subject)
            cache.cnpj_cpf = cert.cnpj_cpf
            cache.tipo = _sanitizar_tipo(cert.tipo)
            cache.papel = cert.papel
            cache.valido_de = cert.valido_de
            cache.valido_ate = cert.valido_ate
            cache.vencido = cert.vencido
            cache.atualizado_em = utcnow()
        else:
            db.add(
                CertificadoCache(
                    usuario_id=uid,
                    thumbprint=cert.thumbprint,
                    subject=_sanitizar_subject(cert.subject),
                    cnpj_cpf=cert.cnpj_cpf,
                    tipo=_sanitizar_tipo(cert.tipo),
                    papel=cert.papel,
                    e_contador=False,
                    valido_de=cert.valido_de,
                    valido_ate=cert.valido_ate,
                    vencido=cert.vencido,
                )
            )

    try:
        db.commit()
    except Exception:
        db.rollback()
        raise
    return certs


def marcar_como_contador(db: Session, thumbprint: str) -> tuple[bool, str]:
    thumbprint = (thumbprint or "").replace(" ", "").upper()
    cache = certificados_cache_query(db).filter_by(thumbprint=thumbprint).first()
    if not cache:
        return (
            False,
            "Certificado não encontrado no inventário. Clique em Atualizar certificados no site.",
        )

    if cache.e_contador:
        return True, "Certificado já está marcado como contador."

    total_contadores = certificados_cache_query(db).filter_by(e_contador=True).count()
    if total_contadores >= MAX_CERTIFICADOS_CONTADOR:
        return False, f"Máximo de {MAX_CERTIFICADOS_CONTADOR} certificados de contador permitidos."

    cache.e_contador = True
    cache.papel = "contador"
    db.commit()
    invalidar_cache_certificados()
    return True, "Certificado marcado como contador (RS/SC)."


def desmarcar_contador(db: Session, thumbprint: str) -> tuple[bool, str]:
    thumbprint = (thumbprint or "").replace(" ", "").upper()
    cache = certificados_cache_query(db).filter_by(thumbprint=thumbprint).first()
    if not cache:
        return False, "Certificado não encontrado."

    cache.e_contador = False
    cert_temp = CertificadoInfo(
        thumbprint=cache.thumbprint,
        subject=cache.subject,
        cnpj_cpf=cache.cnpj_cpf,
        tipo=cache.tipo,
        papel="empresa",
        e_contador=False,
        valido_de=cache.valido_de,
        valido_ate=cache.valido_ate,
        vencido=cache.vencido,
    )
    cache.papel = _papel_automatico(cert_temp)
    db.commit()
    invalidar_cache_certificados()
    return True, "Certificado desmarcado como contador."


def _aplicar_vinculo_empresa(
    empresa: Empresa,
    lista: list[CertificadoInfo],
    stats: dict[str, int] | None = None,
) -> None:
    if not lista:
        empresa.certificado_status = StatusCertificado.NAO_ENCONTRADO.value
        empresa.certificado_thumbprint = None
        empresa.certificado_validade = None
        if stats is not None:
            stats["nao_encontrados"] += 1
        return

    if len(lista) > 1:
        validos = [c for c in lista if not c.vencido]
        escolhido = max(
            validos or lista,
            key=lambda c: ensure_utc(c.valido_ate) or utc_min(),
        )
        empresa.certificado_thumbprint = escolhido.thumbprint
        empresa.certificado_validade = escolhido.valido_ate
        empresa.certificado_status = (
            StatusCertificado.VENCIDO.value if escolhido.vencido else StatusCertificado.MULTIPLOS.value
        )
        if stats is not None:
            stats["multiplos"] += 1
            if escolhido.vencido:
                stats["vencidos"] += 1
            else:
                stats["vinculados"] += 1
        return

    cert = lista[0]
    empresa.certificado_thumbprint = cert.thumbprint
    empresa.certificado_validade = cert.valido_ate
    if cert.vencido:
        empresa.certificado_status = StatusCertificado.VENCIDO.value
        if stats is not None:
            stats["vencidos"] += 1
    else:
        empresa.certificado_status = StatusCertificado.VINCULADO.value
        if stats is not None:
            stats["vinculados"] += 1


def _cache_para_cert_info(cache: CertificadoCache) -> CertificadoInfo:
    return CertificadoInfo(
        thumbprint=cache.thumbprint,
        subject=cache.subject,
        cnpj_cpf=cache.cnpj_cpf,
        tipo=cache.tipo,
        papel=cache.papel,
        e_contador=bool(cache.e_contador),
        valido_de=cache.valido_de,
        valido_ate=cache.valido_ate,
        vencido=cache.vencido,
    )


def _buscar_certs_cnpj_cache(db: Session, cnpj: str) -> list[CertificadoInfo]:
    caches = (
        certificados_cache_query(db)
        .filter_by(cnpj_cpf=cnpj, tipo="cnpj")
        .all()
    )
    return [_cache_para_cert_info(c) for c in caches]


def vincular_certificado_empresa(
    db: Session,
    empresa: Empresa,
    force_refresh: bool = False,
) -> None:
    """Vincula certificado de uma única empresa — usa cache local, sem varrer tudo."""
    cnpj = limpar_cnpj(empresa.cnpj)
    cache_vazio = certificados_cache_query(db).count() == 0

    if force_refresh or cache_vazio:
        sincronizar_certificados(db, force_refresh=force_refresh)

    lista = _buscar_certs_cnpj_cache(db, cnpj)
    _aplicar_vinculo_empresa(empresa, lista)
    db.commit()


def vincular_certificados_empresas(db: Session, force_refresh: bool = False) -> dict[str, int]:
    certs = sincronizar_certificados(db, force_refresh=force_refresh)
    certs_por_cnpj: dict[str, list[CertificadoInfo]] = {}

    for cert in certs:
        if cert.tipo == "cnpj" and cert.cnpj_cpf:
            certs_por_cnpj.setdefault(cert.cnpj_cpf, []).append(cert)

    stats = {"vinculados": 0, "nao_encontrados": 0, "vencidos": 0, "multiplos": 0}

    empresas = empresas_query(db).all()
    for empresa in empresas:
        cnpj = limpar_cnpj(empresa.cnpj)
        lista = certs_por_cnpj.get(cnpj, [])
        _aplicar_vinculo_empresa(empresa, lista, stats)

    db.commit()
    return stats


def obter_certificados_contador(db: Session) -> list[CertificadoInfo]:
    """Certificados marcados como contador — usa cache local (não depende de varredura Windows)."""
    caches = (
        certificados_cache_query(db)
        .filter_by(e_contador=True)
        .order_by(CertificadoCache.subject)
        .all()
    )
    return [_cache_para_cert_info(c) for c in caches]


def obter_certificado_contador(db: Session) -> CertificadoInfo | None:
    contadores = obter_certificados_contador(db)
    if not contadores:
        return None
    return max(contadores, key=lambda c: ensure_utc(c.valido_ate) or utc_min())
