"""Prepara certificados para exibição na interface."""

from dataclasses import dataclass
from datetime import datetime

from sqlalchemy.orm import Session

from app.models.empresa import Empresa, limpar_cnpj
from app.services.auth.scope import empresas_query
from app.services.certificados.windows import PAPEL_LABELS, CertificadoInfo
from app.utils.formatadores import extrair_nome_certificado, formatar_documento


@dataclass
class CertificadoExibicao:
    thumbprint: str
    nome: str
    documento: str
    tipo: str
    papel: str
    e_contador: bool
    valido_ate: datetime | None
    vencido: bool
    subject: str


def preparar_certificados_exibicao(
    certs: list[CertificadoInfo],
    db: Session,
    mostrar_todos: bool = False,
) -> list[CertificadoExibicao]:
    empresas_por_cnpj = {
        limpar_cnpj(e.cnpj): e
        for e in empresas_query(db).all()
    }

    resultado: list[CertificadoExibicao] = []
    for cert in certs:
        vinculado_empresa = bool(cert.cnpj_cpf and cert.cnpj_cpf in empresas_por_cnpj)

        if not mostrar_todos and not vinculado_empresa and not cert.e_contador:
            continue

        nome = extrair_nome_certificado(cert.subject)
        if vinculado_empresa:
            nome = empresas_por_cnpj[cert.cnpj_cpf].razao_social

        resultado.append(
            CertificadoExibicao(
                thumbprint=cert.thumbprint,
                nome=nome,
                documento=formatar_documento(cert.cnpj_cpf, cert.tipo),
                tipo=cert.tipo.upper(),
                papel=PAPEL_LABELS.get(cert.papel, cert.papel),
                e_contador=cert.e_contador,
                valido_ate=cert.valido_ate,
                vencido=cert.vencido,
                subject=cert.subject,
            )
        )

    resultado.sort(key=lambda c: (c.vencido, c.e_contador is False, c.nome.lower()))
    return resultado


def contar_certificados_vencidos(certs: list[CertificadoInfo]) -> int:
    return sum(1 for c in certs if c.vencido)
