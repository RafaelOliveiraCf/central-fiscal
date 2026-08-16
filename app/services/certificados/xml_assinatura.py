"""Assinatura XML com certificado do repositório Windows (A1/A3)."""

from __future__ import annotations

import sys
from dataclasses import dataclass

from cryptography import x509
from cryptography.hazmat.backends import default_backend
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding
from cryptography.hazmat.primitives.serialization import Encoding
from lxml import etree
import signxml

from app.services.certificados.mtls import CertificadoMtlsError, _thumbprint_normalizado


class XMLSignerNFe(signxml.XMLSigner):
    """NF-e ainda exige RSA-SHA1 no evento de manifestação."""

    def check_deprecated_methods(self):
        return


@dataclass
class _MaterialCertificado:
    cert_pem: bytes
    private_key: object


def _localizar_certificado(thumbprint: str):
    if sys.platform != "win32":
        raise CertificadoMtlsError("Assinatura XML disponível apenas no Windows.")

    import win32crypt

    tp = _thumbprint_normalizado(thumbprint)
    store = win32crypt.CertOpenSystemStore(0, "MY")
    ctx = None
    while True:
        cert = win32crypt.CertEnumCertificatesInStore(store, ctx)
        if cert is None:
            raise CertificadoMtlsError(
                f"Certificado com thumbprint {thumbprint} não encontrado no repositório."
            )
        ctx = cert
        if cert["sha1Hash"].hex().upper() == tp:
            return cert
    raise CertificadoMtlsError("Certificado não encontrado.")  # pragma: no cover


class _ChavePrivadaWindows:
    """Proxy RSA para chave não exportável no Windows Certificate Store."""

    def __init__(self, cert_context) -> None:
        import win32crypt

        self._hcryptprov, self._key_spec, self._must_free = (
            win32crypt.CryptAcquireCertificatePrivateKey(
                cert_context,
                win32crypt.CRYPT_ACQUIRE_CACHE_FLAG
                | win32crypt.CRYPT_ACQUIRE_COMPARE_KEY_FLAG,
                None,
            )
        )
        cert_der = cert_context["Cert"]
        self._x509 = x509.load_der_x509_certificate(cert_der, default_backend())
        self._public_key = self._x509.public_key()

    @property
    def public_key(self):
        return self._public_key

    def sign(self, data: bytes, pad, algorithm) -> bytes:
        import win32crypt

        if pad is not padding.PKCS1v15():
            raise CertificadoMtlsError("Algoritmo de assinatura não suportado para NF-e.")
        if algorithm is not hashes.SHA1():
            raise CertificadoMtlsError("NF-e exige SHA1 na assinatura do evento.")

        calg = win32crypt.CALG_SHA1
        h_hash = win32crypt.CryptCreateHash(self._hcryptprov, calg, 0, 0)
        try:
            win32crypt.CryptHashData(h_hash, data, 0)
            return win32crypt.CryptSignHash(h_hash, self._key_spec)
        finally:
            win32crypt.CryptDestroyHash(h_hash)


def _carregar_material(thumbprint: str) -> _MaterialCertificado:
    cert_ctx = _localizar_certificado(thumbprint)
    x509_cert = x509.load_der_x509_certificate(cert_ctx["Cert"], default_backend())
    return _MaterialCertificado(
        cert_pem=x509_cert.public_bytes(Encoding.PEM),
        private_key=_ChavePrivadaWindows(cert_ctx),
    )


def assinar_elemento_nfe(
    xml_element: etree._Element,
    thumbprint: str,
    reference_id: str,
) -> bytes:
    """
    Assina um elemento XML (enveloped) referenciando o atributo Id.

    Usado em eventos de manifestação NF-e (infEvento).
    """
    material = _carregar_material(thumbprint)
    signer = XMLSignerNFe(
        method=signxml.methods.enveloped,
        signature_algorithm="rsa-sha1",
        digest_algorithm="sha1",
        c14n_algorithm="http://www.w3.org/TR/2001/REC-xml-c14n-20010315",
    )
    signer.excise_empty_xmlns_declarations = True

    signed_root = signer.sign(
        xml_element,
        key=material.private_key,
        cert=material.cert_pem,
        reference_uri=f"#{reference_id}",
    )

    element_signed = signed_root.find(f".//*[@Id='{reference_id}']")
    signature = signed_root.find(".//{http://www.w3.org/2000/09/xmldsig#}Signature")
    if element_signed is not None and signature is not None:
        parent = element_signed.getparent()
        if parent is not None:
            parent.append(signature)

    return etree.tostring(signed_root, encoding="utf-8", xml_declaration=True)
