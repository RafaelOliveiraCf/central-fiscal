"""Captura NFSe Panambi/RS via Atende.Net (HTTP Basic + multipart)."""

from __future__ import annotations

import re
import time
import xml.etree.ElementTree as ET
from typing import Callable, Iterable

import httpx
from sqlalchemy.orm import Session

from app.config import (
    CAPTURA_PANAMBI_EMPTY_STREAK,
    CAPTURA_PANAMBI_MAX_NUMEROS,
    NFSE_PANAMBI_START_NUMBER,
)
from app.models.captura import NsuControle, TipoDocumento
from app.models.empresa import Empresa
from app.services.configuracao.panambi import obter_credenciais_panambi
from app.services.captura.pdf.panambi import gerar_pdf_nfse_panambi
from app.services.captura.utils import (
    DocumentoBaixado,
    competencia_do_documento,
    decodificar_resposta_panambi,
    eh_xml_nfse_panambi,
    extrair_chave_nfse,
    extrair_data_emissao_nfse,
    extrair_numero_nfse,
    xml_panambi_para_utf8_bytes,
)
from app.services.certificados.mtls import CertificadoMtlsError

NSU_TIPO = "nfse_panambi"

_PESQUISA_TEMPLATE = """<?xml version="1.0" encoding="UTF-8"?>
<nfse>
  <pesquisa>
    <numero>{NUMBER}</numero>
    <serie_nfse>{SERIE}</serie_nfse>
    <cadastro>{CADASTRO}</cadastro>
  </pesquisa>
</nfse>
"""


def _obter_checkpoint(db: Session, empresa_id: int) -> int:
    registro = (
        db.query(NsuControle)
        .filter_by(empresa_id=empresa_id, tipo_documento=NSU_TIPO)
        .first()
    )
    if registro and registro.ultimo_nsu.isdigit():
        return int(registro.ultimo_nsu)
    return NFSE_PANAMBI_START_NUMBER - 1


def _salvar_checkpoint(db: Session, empresa_id: int, numero: int) -> None:
    valor = str(numero)
    registro = (
        db.query(NsuControle)
        .filter_by(empresa_id=empresa_id, tipo_documento=NSU_TIPO)
        .first()
    )
    if registro:
        registro.ultimo_nsu = valor
    else:
        db.add(
            NsuControle(
                empresa_id=empresa_id,
                tipo_documento=NSU_TIPO,
                ultimo_nsu=valor,
            )
        )
    db.commit()


def resetar_checkpoint_panambi(
    db: Session,
    empresa_ids: Iterable[int] | None = None,
) -> int:
    """Reinicia a varredura Panambi (último número = 0)."""
    valor = str(NFSE_PANAMBI_START_NUMBER - 1)
    reiniciados = 0

    if empresa_ids is not None:
        ids = list(empresa_ids)
        registros = (
            db.query(NsuControle)
            .filter(
                NsuControle.tipo_documento == NSU_TIPO,
                NsuControle.empresa_id.in_(ids),
            )
            .all()
        )
        vistos: set[int] = set()
        for registro in registros:
            registro.ultimo_nsu = valor
            vistos.add(registro.empresa_id)
            reiniciados += 1
        for empresa_id in ids:
            if empresa_id not in vistos:
                db.add(
                    NsuControle(
                        empresa_id=empresa_id,
                        tipo_documento=NSU_TIPO,
                        ultimo_nsu=valor,
                    )
                )
                reiniciados += 1
    else:
        for registro in db.query(NsuControle).filter_by(tipo_documento=NSU_TIPO).all():
            registro.ultimo_nsu = valor
            reiniciados += 1

    db.commit()
    return reiniciados


def _montar_pesquisa_xml(cnpj: str, numero: int, *, cadastro: str, serie: str) -> str:
    cnpj_limpo = re.sub(r"\D", "", cnpj)
    return (
        _PESQUISA_TEMPLATE.replace("{NUMBER}", str(numero))
        .replace("{SERIE}", serie)
        .replace("{CADASTRO}", cadastro)
        .replace("{CNPJ}", cnpj_limpo)
    )


def _erro_panambi(corpo: str) -> str | None:
    if not corpo.strip():
        return None
    try:
        root = ET.fromstring(corpo)
    except ET.ParseError:
        return None
    if root.tag.split("}")[-1].lower() != "retorno":
        return None
    for elem in root.iter():
        if elem.tag.split("}")[-1].lower() == "codigo" and elem.text:
            return elem.text.strip()
    return None


def _nota_panambi_presente(corpo: str) -> bool:
    return bool(corpo.strip()) and eh_xml_nfse_panambi(
        xml_panambi_para_utf8_bytes(corpo)
    )


def _extrair_nfse_xmls(corpo: str) -> list[bytes]:
    if not corpo.strip():
        return []

    if _nota_panambi_presente(corpo):
        return [xml_panambi_para_utf8_bytes(corpo)]

    try:
        root = ET.fromstring(corpo)
    except ET.ParseError:
        return []

    nos: list[ET.Element] = []
    for elem in root.iter():
        tag = elem.tag.split("}")[-1]
        if tag in ("CompNfse", "Nfse"):
            if not any(
                anc.tag.split("}")[-1] in ("CompNfse", "Nfse")
                for anc in elem.iter()
                if anc is not elem
            ):
                nos.append(elem)

    if not nos and root.tag.split("}")[-1] in ("CompNfse", "Nfse"):
        nos = [root]

    resultado: list[bytes] = []
    for no in nos:
        xml_bytes = ET.tostring(no, encoding="utf-8", xml_declaration=True)
        resultado.append(xml_bytes)
    return resultado


def _montar_documento_panambi(
    xml_bytes: bytes,
    *,
    numero: int,
) -> DocumentoBaixado | None:
    chave = extrair_chave_nfse(xml_bytes)
    if not chave:
        return None

    pdf_bytes = gerar_pdf_nfse_panambi(xml_bytes)
    if not pdf_bytes:
        return None

    return DocumentoBaixado(
        tipo=TipoDocumento.NFSE.value,
        chave_acesso=chave,
        xml_bytes=xml_bytes,
        data_emissao=extrair_data_emissao_nfse(xml_bytes),
        numero=extrair_numero_nfse(xml_bytes) or str(numero),
        nsu=str(numero),
        pdf_bytes=pdf_bytes,
    )


def _credenciais_empresa_panambi(db: Session, empresa: Empresa) -> tuple:
    credenciais = obter_credenciais_panambi(db)
    if not credenciais.username or not credenciais.password:
        raise CertificadoMtlsError(
            "NFSe Panambi: configure usuário e senha do Atende.Net na aba Certificados "
            "(após marcar o certificado do contador)."
        )
    cadastro = (empresa.cadastro_economico or credenciais.cadastro or "").strip()
    if not cadastro:
        raise CertificadoMtlsError(
            f"NFSe Panambi: empresa {empresa.razao_social} sem cadastro econômico. "
            "Importe a carteira Panambi (Relatorio.xlsx) ou informe o cadastro municipal."
        )
    serie = (empresa.nfse_serie or credenciais.serie or "1").strip() or "1"
    return credenciais, cadastro, serie


def _consultar_numero_panambi(
    client: httpx.Client,
    *,
    endpoint: str,
    auth: tuple[str, str],
    empresa: Empresa,
    numero: int,
    cadastro: str,
    serie: str,
) -> tuple[list[bytes], bool]:
    """Retorna (xmls, nota_inexistente)."""
    xml_pesquisa = _montar_pesquisa_xml(
        empresa.cnpj,
        numero,
        cadastro=cadastro,
        serie=serie,
    )
    response = client.post(
        endpoint,
        auth=auth,
        files={
            "f1": ("pesquisa.xml", xml_pesquisa.encode("utf-8"), "application/xml"),
        },
    )
    if response.status_code in (401, 403):
        raise CertificadoMtlsError(
            f"Panambi rejeitou o acesso (HTTP {response.status_code}). "
            "Verifique usuário e senha do portal Atende.Net."
        )
    if response.status_code >= 500 or response.status_code == 429:
        raise CertificadoMtlsError(
            f"Panambi indisponível (HTTP {response.status_code}). Tente mais tarde."
        )
    if response.status_code < 200 or response.status_code >= 300:
        preview = decodificar_resposta_panambi(response.content)[:200]
        raise CertificadoMtlsError(
            f"Panambi HTTP {response.status_code}: {preview}"
        )
    corpo = decodificar_resposta_panambi(response.content)
    if _erro_panambi(corpo):
        return [], True
    return _extrair_nfse_xmls(corpo), False


def _processar_xmls_numero(
    xmls: list[bytes],
    *,
    numero: int,
    chaves_existentes: set[str],
    resultado: list[DocumentoBaixado],
    on_documento: Callable[[DocumentoBaixado], bool | None] | None,
    on_pulado: Callable[[str | None], None] | None,
) -> bool:
    """Processa XMLs de um número. Retorna True se o número foi confirmado."""
    numero_confirmado = False
    for xml_bytes in xmls:
        chave = extrair_chave_nfse(xml_bytes)
        if not chave:
            continue

        if chave in chaves_existentes:
            if on_pulado:
                comp = competencia_do_documento(
                    TipoDocumento.NFSE.value,
                    xml_bytes,
                    extrair_data_emissao_nfse(xml_bytes),
                )
                on_pulado(comp)
            numero_confirmado = True
            continue

        doc = _montar_documento_panambi(xml_bytes, numero=numero)
        if not doc:
            continue

        resultado.append(doc)
        salvo = False
        if on_documento:
            retorno = on_documento(doc)
            salvo = retorno is not False if retorno is not None else True
        if salvo:
            chaves_existentes.add(chave)
            numero_confirmado = True
    return numero_confirmado


def repor_numeros_panambi_empresa(
    db: Session,
    empresa: Empresa,
    numeros: Iterable[int],
    chaves_existentes: set[str],
    on_progress: Callable[[str], None] | None = None,
    on_documento: Callable[[DocumentoBaixado], bool | None] | None = None,
    on_pulado: Callable[[str | None], None] | None = None,
) -> list[DocumentoBaixado]:
    """
    Rebaixa notas específicas (ex.: arquivos apagados manualmente).

    Não altera o checkpoint sequencial — útil quando o checkpoint já passou
    do número da nota que precisa ser recuperada.
    """
    credenciais, cadastro, serie = _credenciais_empresa_panambi(db, empresa)
    numeros_unicos = sorted({int(n) for n in numeros if int(n) > 0})
    if not numeros_unicos:
        return []

    resultado: list[DocumentoBaixado] = []
    auth = (credenciais.username, credenciais.password)
    with httpx.Client(timeout=90) as client:
        for numero in numeros_unicos:
            if on_progress:
                on_progress(f"Rebaixando NFSe Panambi — nota {numero}")
            xmls, nota_inexistente = _consultar_numero_panambi(
                client,
                endpoint=credenciais.endpoint,
                auth=auth,
                empresa=empresa,
                numero=numero,
                cadastro=cadastro,
                serie=serie,
            )
            if nota_inexistente or not xmls:
                continue
            _processar_xmls_numero(
                xmls,
                numero=numero,
                chaves_existentes=chaves_existentes,
                resultado=resultado,
                on_documento=on_documento,
                on_pulado=on_pulado,
            )
            time.sleep(0.5)
    return resultado


def capturar_nfse_panambi_empresa(
    db: Session,
    empresa: Empresa,
    competencia: str,
    thumbprint: str,
    chaves_existentes: set[str],
    on_progress: Callable[[str], None] | None = None,
    on_documento: Callable[[DocumentoBaixado], bool | None] | None = None,
    on_pulado: Callable[[str | None], None] | None = None,
    on_checkpoint: Callable[[int], None] | None = None,
) -> list[DocumentoBaixado]:
    credenciais, cadastro, serie = _credenciais_empresa_panambi(db, empresa)

    resultado: list[DocumentoBaixado] = []
    inicio = _obter_checkpoint(db, empresa.id) + 1
    fim = inicio + CAPTURA_PANAMBI_MAX_NUMEROS - 1
    vazio_consecutivo = 0

    auth = (credenciais.username, credenciais.password)
    with httpx.Client(timeout=90) as client:
        for numero in range(inicio, fim + 1):
            if on_progress:
                on_progress(f"NFSe Panambi — nota {numero}")

            try:
                xmls, nota_inexistente = _consultar_numero_panambi(
                    client,
                    endpoint=credenciais.endpoint,
                    auth=auth,
                    empresa=empresa,
                    numero=numero,
                    cadastro=cadastro,
                    serie=serie,
                )
            except httpx.HTTPError as exc:
                raise CertificadoMtlsError(f"Falha ao consultar Panambi: {exc}") from exc

            if nota_inexistente:
                vazio_consecutivo += 1
                _salvar_checkpoint(db, empresa.id, numero)
                if vazio_consecutivo >= CAPTURA_PANAMBI_EMPTY_STREAK:
                    if on_progress:
                        on_progress(
                            f"Panambi: {CAPTURA_PANAMBI_EMPTY_STREAK} números sem nota — pausa."
                        )
                    break
                continue

            if not xmls:
                if on_progress:
                    on_progress(
                        f"Panambi nº {numero}: resposta sem nota reconhecida — mantendo checkpoint."
                    )
                continue

            vazio_consecutivo = 0
            numero_confirmado = _processar_xmls_numero(
                xmls,
                numero=numero,
                chaves_existentes=chaves_existentes,
                resultado=resultado,
                on_documento=on_documento,
                on_pulado=on_pulado,
            )

            if numero_confirmado:
                if on_checkpoint:
                    on_checkpoint(numero)
                else:
                    _salvar_checkpoint(db, empresa.id, numero)
            elif on_progress:
                on_progress(
                    f"Panambi nº {numero}: nota encontrada, mas não confirmada — checkpoint mantido."
                )

            time.sleep(0.5)

    return resultado
