"""Cliente HTTP com certificado digital do Windows (mTLS via SChannel)."""

from __future__ import annotations

import sys
from contextlib import contextmanager


class CertificadoMtlsError(Exception):
    pass


def _thumbprint_normalizado(thumbprint: str) -> str:
    return (thumbprint or "").replace(" ", "").upper()


@contextmanager
def cliente_mtls(thumbprint: str, timeout: float = 60.0):
    """
    Context manager que fornece httpx.Client com mTLS via Windows SChannel.

    Usa o certificado diretamente do repositório Windows — sem exportar a chave
    privada (compatível com A1 e A3/token).
    """
    if sys.platform != "win32":
        raise CertificadoMtlsError("Certificados Windows disponíveis apenas no Windows.")

    tp = _thumbprint_normalizado(thumbprint)
    if not tp:
        raise CertificadoMtlsError("Thumbprint do certificado não informado.")

    try:
        from requests_schannel.httpx_transport import create_httpx_client

        with create_httpx_client(client_cert_thumbprint=tp, timeout=timeout) as client:
            yield client
    except CertificadoMtlsError:
        raise
    except Exception as exc:
        mensagem = str(exc).strip() or exc.__class__.__name__
        raise CertificadoMtlsError(
            "Não foi possível usar o certificado para comunicação segura. "
            f"Verifique se o certificado está instalado e o token conectado. ({mensagem})"
        ) from exc
