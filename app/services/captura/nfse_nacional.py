"""Captura NFSe via Ambiente de Dados Nacional (ADN) — API REST de contribuintes."""

from __future__ import annotations

import base64
import gzip
import socket
import threading
import time
from typing import Any, Callable
from urllib.parse import urlparse

from sqlalchemy.orm import Session

from app.config import (
    CAPTURA_NFE_MAX_LOTES,
    CAPTURA_NFSE_COOLDOWN_MAX,
    CAPTURA_NFSE_COOLDOWN_MIN,
    CAPTURA_NFSE_INTERVALO,
    CAPTURA_NFSE_INTERVALO_SEM_DOCS,
    CAPTURA_NFSE_MAX_RETRIES,
    CAPTURA_NFSE_RETRY_BACKOFF,
    CAPTURA_NFSE_TIMEOUT_EMPRESA,
    NFSE_ADN_BASE_URL,
)
from app.models.captura import NsuControle, TipoDocumento
from app.models.empresa import Empresa
from app.services.captura.adn_client import consultar_dfe
from app.services.captura.adn_cooldown import aguardar_cooldown, registrar_cooldown
from app.services.captura.utils import (
    DocumentoBaixado,
    competencia_do_documento,
    extrair_chave_nfse,
    extrair_data_emissao_nfse,
)
from app.services.certificados.mtls import CertificadoMtlsError

_STATUS_SEM_DOCUMENTOS = {"NENHUM_DOCUMENTO_LOCALIZADO"}
_STATUS_COM_DOCUMENTOS = {"DOCUMENTOS_LOCALIZADOS"}

_adn_lock = threading.Lock()
_ultima_requisicao_adn = 0.0


class AdnRateLimitError(CertificadoMtlsError):
    """Limite de requisições do ADN — recuperável com espera."""


class AdnRedeError(CertificadoMtlsError):
    """Falha transitória de rede/DNS — recuperável com nova tentativa."""


def _obter_nsu(db: Session, empresa_id: int) -> int:
    registro = (
        db.query(NsuControle)
        .filter_by(empresa_id=empresa_id, tipo_documento=TipoDocumento.NFSE.value)
        .first()
    )
    if registro and registro.ultimo_nsu:
        return int(registro.ultimo_nsu)
    return 0


def _salvar_nsu(db: Session, empresa_id: int, ultimo_nsu: int) -> None:
    valor = str(ultimo_nsu)
    registro = (
        db.query(NsuControle)
        .filter_by(empresa_id=empresa_id, tipo_documento=TipoDocumento.NFSE.value)
        .first()
    )
    if registro:
        registro.ultimo_nsu = valor
    else:
        db.add(
            NsuControle(
                empresa_id=empresa_id,
                tipo_documento=TipoDocumento.NFSE.value,
                ultimo_nsu=valor,
            )
        )
    db.commit()


def _campo(payload: dict[str, Any], *nomes: str) -> Any:
    for nome in nomes:
        if nome in payload:
            return payload[nome]
        alvo = nome.lower()
        for chave, valor in payload.items():
            if chave.lower() == alvo:
                return valor
    return None


def _decode_arquivo_xml(arquivo_xml: str) -> bytes | None:
    try:
        raw = base64.b64decode(arquivo_xml.strip())
        try:
            return gzip.decompress(raw)
        except OSError:
            return raw
    except Exception:
        return None


def _parse_retry_after(valor: str | None) -> float:
    if not valor:
        return 0.0
    try:
        return max(0.0, float(valor.strip()))
    except ValueError:
        return CAPTURA_NFSE_COOLDOWN_MIN


def _status_http(response_or_exc: Any) -> int | None:
    for alvo in (response_or_exc, getattr(response_or_exc, "response", None)):
        if alvo is None:
            continue
        status = getattr(alvo, "status_code", None)
        if status is None:
            continue
        try:
            return int(status)
        except (TypeError, ValueError):
            continue
    return None


def eh_erro_rede(exc: Any) -> bool:
    if isinstance(exc, (ConnectionError, TimeoutError)):
        return True
    if isinstance(exc, OSError) and getattr(exc, "errno", None) in (11001, 11002, 10051, 10060):
        return True
    texto = str(exc).lower()
    return any(
        trecho in texto
        for trecho in (
            "getaddrinfo",
            "11001",
            "11002",
            "name or service not known",
            "temporary failure in name resolution",
            "network is unreachable",
            "timed out",
            "timeout",
            "connection refused",
            "connection reset",
            "failed to establish a new connection",
        )
    )


def _host_adn() -> str:
    host = urlparse(NFSE_ADN_BASE_URL).hostname
    if not host:
        raise CertificadoMtlsError(f"URL do ADN inválida: {NFSE_ADN_BASE_URL}")
    return host


def _verificar_dns_adn() -> None:
    host = _host_adn()
    try:
        socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    except OSError as exc:
        raise CertificadoMtlsError(
            f"Sem conexão com o servidor NFSe ({host}). "
            "Verifique sua internet, VPN e firewall — tente abrir "
            f"https://{host} no navegador. "
            f"Detalhe: {exc}"
        ) from exc


def eh_rate_limit_adn(response_or_exc: Any) -> bool:
    status = _status_http(response_or_exc)
    if status in (429, 503):
        return True
    texto = str(response_or_exc).lower()
    return any(
        trecho in texto
        for trecho in (
            "429",
            "too many requests",
            "excesso de requisi",
            "limitou requisi",
            "bloqueou por excesso",
        )
    )


def _calcular_espera_rate_limit(tentativa: int, retry_after: str | None) -> float:
    backoff = CAPTURA_NFSE_RETRY_BACKOFF[
        min(tentativa, len(CAPTURA_NFSE_RETRY_BACKOFF) - 1)
    ]
    return min(
        CAPTURA_NFSE_COOLDOWN_MAX,
        max(CAPTURA_NFSE_COOLDOWN_MIN, _parse_retry_after(retry_after), backoff),
    )


def _aguardar_rate_limit(
    tentativa: int,
    retry_after: str | None,
    on_progress: Callable[[str], None] | None,
    cnpj: str | None = None,
) -> None:
    espera = _calcular_espera_rate_limit(tentativa, retry_after)
    registrar_cooldown(espera, cnpj)
    if cnpj:
        registrar_cooldown(espera, None)
    if on_progress:
        on_progress(
            f"ADN limitou requisições — aguardando {int(espera)}s "
            f"(tentativa {tentativa + 1})…"
        )
    time.sleep(espera)


def _aguardar_rede(
    tentativa: int,
    on_progress: Callable[[str], None] | None,
) -> None:
    espera = min(60.0, 5.0 * (tentativa + 1))
    if on_progress:
        on_progress(
            f"Sem conexão com ADN ({_host_adn()}) — nova tentativa em {int(espera)}s…"
        )
    time.sleep(espera)


def _aguardar_intervalo_adn() -> None:
    global _ultima_requisicao_adn
    agora = time.monotonic()
    espera = CAPTURA_NFSE_INTERVALO - (agora - _ultima_requisicao_adn)
    if espera > 0:
        time.sleep(espera)
    _ultima_requisicao_adn = time.monotonic()


def _executar_consulta_adn(
    thumbprint: str,
    cnpj: str,
    nsu: int,
    on_progress: Callable[[str], None] | None = None,
) -> tuple[int, dict[str, Any] | list[Any] | None]:
    with _adn_lock:
        aguardar_cooldown(on_progress, cnpj)
        _aguardar_intervalo_adn()
        return consultar_dfe(nsu, thumbprint)


def _consultar_lote_uma_vez(
    thumbprint: str,
    cnpj: str,
    nsu: int,
    on_progress: Callable[[str], None] | None = None,
) -> dict[str, Any] | list[Any] | None:
    """
    Uma única chamada HTTP ao ADN (sem retry interno).

    Mesmo formato do NFSE_dist: GET /contribuintes/DFe/{nsu} via curl + Schannel.
    """
    try:
        status, payload = _executar_consulta_adn(thumbprint, cnpj, nsu, on_progress)
    except Exception as exc:
        if eh_rate_limit_adn(exc):
            raise AdnRateLimitError(str(exc)) from exc
        if eh_erro_rede(exc):
            raise AdnRedeError(str(exc)) from exc
        raise CertificadoMtlsError(f"Falha de rede ao consultar NFSe: {exc}") from exc

    if status in (429, 503):
        registrar_cooldown(CAPTURA_NFSE_COOLDOWN_MAX, cnpj)
        registrar_cooldown(CAPTURA_NFSE_COOLDOWN_MAX, None)
        raise AdnRateLimitError(f"HTTP {status}")

    if status == 0:
        raise AdnRedeError(f"Sem resposta do ADN ({_host_adn()}).")

    if status == 204:
        return None

    if status in (200, 400, 404):
        if payload is None and status == 200:
            raise CertificadoMtlsError("ADN NFSe retornou HTTP 200 com corpo vazio.")
        return payload

    raise CertificadoMtlsError(
        f"ADN NFSe retornou HTTP {status or 'desconhecido'}."
    )


def _consultar_lote_com_retry(
    thumbprint: str,
    cnpj: str,
    nsu: int,
    on_progress: Callable[[str], None] | None,
    deadline: float,
) -> dict[str, Any] | list[Any] | None:
    ultimo_erro: Exception | None = None

    for tentativa in range(CAPTURA_NFSE_MAX_RETRIES):
        if time.monotonic() >= deadline:
            break
        try:
            return _consultar_lote_uma_vez(thumbprint, cnpj, nsu, on_progress)
        except AdnRateLimitError as exc:
            ultimo_erro = exc
            if time.monotonic() >= deadline:
                break
            _aguardar_rate_limit(tentativa, None, on_progress, cnpj)
        except AdnRedeError as exc:
            ultimo_erro = exc
            if time.monotonic() >= deadline:
                break
            _aguardar_rede(tentativa, on_progress)

    if isinstance(ultimo_erro, AdnRateLimitError):
        registrar_cooldown(CAPTURA_NFSE_COOLDOWN_MAX, cnpj)
        raise AdnRateLimitError(
            f"ADN limitou requisições para este CNPJ — aguarde o cooldown antes de nova consulta."
        ) from ultimo_erro

    if isinstance(ultimo_erro, AdnRedeError):
        raise AdnRedeError(
            f"Não foi possível conectar ao ADN ({_host_adn()}) após várias tentativas. "
            "Verifique sua internet e tente novamente."
        ) from ultimo_erro

    raise CertificadoMtlsError("Falha ao consultar NFSe: sem resposta do ADN.")


def _extrair_xml_item(item: dict[str, Any]) -> tuple[int, bytes, str | None] | None:
    arquivo = (
        _campo(item, "ArquivoXml")
        or _campo(item, "xml")
        or _campo(item, "xmlConteudo")
        or _campo(item, "xmlNFSe")
    )
    if not arquivo:
        return None
    xml_bytes = _decode_arquivo_xml(str(arquivo))
    if not xml_bytes:
        return None
    nsu_item = int(_campo(item, "NSU") or _campo(item, "nsu") or 0)
    if not nsu_item:
        return None
    chave = _campo(item, "ChaveAcesso") or _campo(item, "chaveAcesso")
    return nsu_item, xml_bytes, str(chave) if chave else None


def _processar_lote(
    payload: dict[str, Any] | list[Any] | None,
) -> tuple[str, list[tuple[int, bytes, str | None]], list[dict[str, Any]], bool]:
    if payload is None:
        return "NENHUM_DOCUMENTO_LOCALIZADO", [], [], False

    if isinstance(payload, list):
        documentos: list[tuple[int, bytes, str | None]] = []
        for item in payload:
            if not isinstance(item, dict):
                continue
            extraido = _extrair_xml_item(item)
            if extraido:
                documentos.append(extraido)
        return (
            "DOCUMENTOS_LOCALIZADOS" if documentos else "NENHUM_DOCUMENTO_LOCALIZADO",
            documentos,
            [],
            len(documentos) == 50,
        )

    status = str(_campo(payload, "StatusProcessamento") or "").upper()
    erros = _campo(payload, "Erros") or []
    lote = (
        _campo(payload, "LoteDFe")
        or _campo(payload, "listaNFSe")
        or _campo(payload, "docs")
        or []
    )

    documentos = []
    for item in lote:
        if not isinstance(item, dict):
            continue
        extraido = _extrair_xml_item(item)
        if extraido:
            documentos.append(extraido)

    if not status:
        status = (
            "DOCUMENTOS_LOCALIZADOS" if documentos else "NENHUM_DOCUMENTO_LOCALIZADO"
        )

    tem_mais = bool(
        _campo(payload, "temMais") or _campo(payload, "continuarConsultando")
    )
    if not tem_mais and len(documentos) == 50:
        tem_mais = True

    return status, documentos, erros, tem_mais


def _capturar_nfse_empresa_impl(
    db: Session,
    empresa: Empresa,
    competencia: str,
    thumbprint: str,
    chaves_existentes: set[str],
    on_progress: Callable[[str], None] | None,
    deadline: float,
    on_documento: Callable[[DocumentoBaixado], None] | None = None,
    on_pulado: Callable[[str | None], None] | None = None,
) -> list[DocumentoBaixado]:
    resultado: list[DocumentoBaixado] = []
    ult_nsu = _obter_nsu(db, empresa.id)
    lotes = 0

    while lotes < CAPTURA_NFE_MAX_LOTES:
        if time.monotonic() >= deadline:
            raise AdnRateLimitError(
                "Tempo máximo aguardando ADN atingido. NSU salvo — retome a captura mais tarde."
            )

        lotes += 1
        nsu_consulta = ult_nsu

        if on_progress:
            on_progress(f"Consultando NFSe NSU {nsu_consulta}…")

        payload = _consultar_lote_com_retry(
            thumbprint, empresa.cnpj, nsu_consulta, on_progress, deadline
        )
        status, documentos, erros, tem_mais = _processar_lote(payload)

        if status == "REJEICAO":
            detalhe = ""
            if erros:
                primeiro = erros[0]
                detalhe = _campo(primeiro, "Descricao") or _campo(primeiro, "Mensagem") or ""
            raise CertificadoMtlsError(
                f"ADN NFSe rejeitou consulta: {detalhe or 'erro desconhecido'}"
            )

        if status in _STATUS_SEM_DOCUMENTOS or not documentos:
            _salvar_nsu(db, empresa.id, ult_nsu)
            if status in _STATUS_SEM_DOCUMENTOS:
                registrar_cooldown(CAPTURA_NFSE_INTERVALO_SEM_DOCS, empresa.cnpj)
            if on_progress:
                on_progress("Sem novos documentos no ADN — empresa em dia.")
            break

        if status not in _STATUS_COM_DOCUMENTOS and status:
            raise CertificadoMtlsError(
                f"ADN NFSe retornou status inesperado: {status or 'vazio'}"
            )

        ult_nsu_lote = ult_nsu
        for nsu_item, xml_bytes, chave_api in documentos:
            ult_nsu_lote = nsu_item
            chave = chave_api or extrair_chave_nfse(xml_bytes)
            if not chave:
                continue
            if chave in chaves_existentes:
                if on_pulado:
                    data_emissao = extrair_data_emissao_nfse(xml_bytes)
                    on_pulado(
                        competencia_do_documento(
                            TipoDocumento.NFSE.value,
                            xml_bytes,
                            data_emissao,
                        )
                    )
                continue
            data_emissao = extrair_data_emissao_nfse(xml_bytes)
            doc = DocumentoBaixado(
                tipo=TipoDocumento.NFSE.value,
                chave_acesso=chave,
                xml_bytes=xml_bytes,
                data_emissao=data_emissao,
                nsu=str(nsu_item),
            )
            resultado.append(doc)
            if on_documento:
                on_documento(doc)
            chaves_existentes.add(chave)

        _salvar_nsu(db, empresa.id, ult_nsu_lote)

        if not tem_mais:
            break

        ult_nsu = ult_nsu_lote

    return resultado


def capturar_nfse_empresa(
    db: Session,
    empresa: Empresa,
    competencia: str,
    thumbprint: str,
    chaves_existentes: set[str],
    on_progress: Callable[[str], None] | None = None,
    on_documento: Callable[[DocumentoBaixado], None] | None = None,
    on_pulado: Callable[[str | None], None] | None = None,
) -> list[DocumentoBaixado]:
    if not thumbprint:
        raise CertificadoMtlsError("Empresa sem certificado vinculado.")

    _verificar_dns_adn()

    deadline = time.monotonic() + CAPTURA_NFSE_TIMEOUT_EMPRESA

    try:
        return _capturar_nfse_empresa_impl(
            db,
            empresa,
            competencia,
            thumbprint,
            chaves_existentes,
            on_progress,
            deadline,
            on_documento,
            on_pulado,
        )
    except AdnRateLimitError:
        registrar_cooldown(CAPTURA_NFSE_COOLDOWN_MAX, empresa.cnpj)
        raise
