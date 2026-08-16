"""Cliente ADN via curl.exe + Schannel (mesmo padrão do NFSE_dist)."""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
from typing import Any

from app.config import NFSE_ADN_BASE_URL


def _curl_cert_arg(thumbprint: str, cert_store: str | None = None) -> str:
    store = (cert_store or "CurrentUser").strip()
    if store not in ("CurrentUser", "LocalMachine"):
        store = "CurrentUser"
    tp = thumbprint.replace(" ", "").upper()
    return f"{store}\\My\\{tp}"


def _read_body_preview(path: str, max_bytes: int = 400) -> str:
    try:
        with open(path, "rb") as handle:
            chunk = handle.read(max_bytes)
        return chunk.decode("utf-8", errors="replace")
    except OSError:
        return ""


def consultar_dfe(
    nsu: int,
    thumbprint: str,
    *,
    cert_store: str | None = None,
    timeout: int = 60,
) -> tuple[int, dict[str, Any] | list[Any] | None]:
    """
    GET /contribuintes/DFe/{nsu} com mTLS via Windows.

    Retorna (status_http, payload_json ou None).
  """
    url = f"{NFSE_ADN_BASE_URL.rstrip('/')}/DFe/{nsu}"
    cert_arg = _curl_cert_arg(thumbprint, cert_store)
    body_file = tempfile.NamedTemporaryFile(delete=False, suffix=".json")
    body_path = body_file.name
    body_file.close()

    cmd = [
        "curl.exe",
        "-s",
        "-L",
        "--cert",
        cert_arg,
        "--connect-timeout",
        str(timeout),
        "-o",
        body_path,
        "-w",
        "%{http_code}",
        url,
    ]

    try:
        result = subprocess.run(cmd, capture_output=True, timeout=timeout + 15)
    except (OSError, subprocess.TimeoutExpired) as exc:
        try:
            os.unlink(body_path)
        except OSError:
            pass
        return 0, None

    raw_code = (result.stdout or b"").strip()
    try:
        status = int(raw_code.decode("ascii", errors="ignore") or "0")
    except ValueError:
        status = 0

    if result.returncode != 0 and status == 0:
        try:
            os.unlink(body_path)
        except OSError:
            pass
        return 0, None

    try:
        if status == 204:
            return 204, None
        if status != 200:
            return status, None
        with open(body_path, "r", encoding="utf-8") as handle:
            text = handle.read().strip()
        if not text:
            return status, None
        return status, json.loads(text)
    except json.JSONDecodeError:
        return status, None
    finally:
        try:
            os.unlink(body_path)
        except OSError:
            pass


def _adn_root_url() -> str:
    return NFSE_ADN_BASE_URL.rstrip("/").removesuffix("/contribuintes")


def _is_valid_pdf(data: bytes) -> bool:
    if not data or len(data) < 5:
        return False
    head = data.lstrip(b"\xef\xbb\xbf")
    return head.startswith(b"%PDF")


def _baixar_danfse_uma_vez(
    chave_acesso: str,
    thumbprint: str,
    *,
    cert_store: str | None = None,
    timeout: int = 45,
) -> tuple[int, bytes | None]:
    """Uma tentativa de GET /danfse/{chave}. Retorna (http_status, pdf_bytes|None)."""
    url = f"{_adn_root_url()}/danfse/{chave_acesso}"
    cert_arg = _curl_cert_arg(thumbprint, cert_store)
    body_file = tempfile.NamedTemporaryFile(delete=False, suffix=".pdf")
    body_path = body_file.name
    body_file.close()

    cmd = [
        "curl.exe",
        "-s",
        "-L",
        "--cert",
        cert_arg,
        "--connect-timeout",
        str(timeout),
        "-o",
        body_path,
        "-w",
        "%{http_code}",
        url,
    ]

    try:
        result = subprocess.run(cmd, capture_output=True, timeout=timeout + 15)
    except (OSError, subprocess.TimeoutExpired):
        try:
            os.unlink(body_path)
        except OSError:
            pass
        return 0, None

    raw_code = (result.stdout or b"").strip()
    try:
        status = int(raw_code.decode("ascii", errors="ignore") or "0")
    except ValueError:
        status = 0

    try:
        if status != 200:
            return status, None
        with open(body_path, "rb") as handle:
            data = handle.read()
        if not _is_valid_pdf(data):
            return status, None
        return status, data
    except OSError:
        return status, None
    finally:
        try:
            os.unlink(body_path)
        except OSError:
            pass


def baixar_danfse(
    chave_acesso: str,
    thumbprint: str,
    *,
    cert_store: str | None = None,
    timeout: int = 45,
    max_retries: int = 6,
) -> bytes | None:
    """Baixa DANFSE (PDF) via GET /danfse/{chave} com mTLS e retry em erros transitórios."""
    import time

    ultimo_status = 0
    for tentativa in range(max_retries):
        status, data = _baixar_danfse_uma_vez(
            chave_acesso,
            thumbprint,
            cert_store=cert_store,
            timeout=timeout,
        )
        if data:
            return data
        ultimo_status = status
        if status not in (0, 429, 503) and 400 <= status < 500:
            return None
        if tentativa >= max_retries - 1:
            break
        espera = min(120.0, 5.0 * (2**tentativa))
        time.sleep(espera)
    return None
