from __future__ import annotations

import re
from datetime import datetime
from enum import Enum

from sqlalchemy import DateTime, ForeignKey, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.config import NFE_NACIONAL_COOLDOWN_SEG
from app.database import Base
from app.utils.datetime_utc import ensure_utc, utcnow


class StatusCertificado(str, Enum):
    VINCULADO = "vinculado"
    NAO_ENCONTRADO = "nao_encontrado"
    VENCIDO = "vencido"
    MULTIPLOS = "multiplos"


STATUS_CERTIFICADO_VALIDO = frozenset({
    StatusCertificado.VINCULADO.value,
    StatusCertificado.MULTIPLOS.value,
})

STATUS_SEM_CERTIFICADO = frozenset({
    StatusCertificado.NAO_ENCONTRADO.value,
    StatusCertificado.VENCIDO.value,
})


def limpar_cnpj(cnpj: str) -> str:
    return re.sub(r"\D", "", cnpj or "")


def formatar_cnpj(cnpj: str) -> str:
    c = limpar_cnpj(cnpj)
    if len(c) != 14:
        return cnpj
    return f"{c[:2]}.{c[2:5]}.{c[5:8]}/{c[8:12]}-{c[12:]}"


class Empresa(Base):
    __tablename__ = "empresas"
    __table_args__ = (UniqueConstraint("usuario_id", "cnpj", name="uq_empresas_usuario_cnpj"),)

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    usuario_id: Mapped[int | None] = mapped_column(
        ForeignKey("usuarios.id"), index=True, nullable=True
    )
    cnpj: Mapped[str] = mapped_column(String(14), index=True)
    razao_social: Mapped[str] = mapped_column(String(255))
    nome_fantasia: Mapped[str | None] = mapped_column(String(255), nullable=True)
    logradouro: Mapped[str | None] = mapped_column(String(255), nullable=True)
    numero: Mapped[str | None] = mapped_column(String(20), nullable=True)
    complemento: Mapped[str | None] = mapped_column(String(100), nullable=True)
    bairro: Mapped[str | None] = mapped_column(String(100), nullable=True)
    municipio: Mapped[str | None] = mapped_column(String(100), nullable=True)
    uf: Mapped[str | None] = mapped_column(String(2), nullable=True)
    cep: Mapped[str | None] = mapped_column(String(10), nullable=True)
    cnae: Mapped[str | None] = mapped_column(String(20), nullable=True)
    situacao_cadastral: Mapped[str | None] = mapped_column(String(50), nullable=True)
    codigo_municipio: Mapped[str | None] = mapped_column(String(10), nullable=True)
    cadastro_economico: Mapped[str | None] = mapped_column(String(20), nullable=True)
    nfse_serie: Mapped[str | None] = mapped_column(String(10), nullable=True, default="1")
    inscricao_estadual: Mapped[str | None] = mapped_column(String(20), nullable=True)
    situacao_inscricao_estadual: Mapped[str | None] = mapped_column(String(40), nullable=True)
    certificado_thumbprint: Mapped[str | None] = mapped_column(String(64), nullable=True)
    certificado_status: Mapped[str] = mapped_column(
        String(20), default=StatusCertificado.NAO_ENCONTRADO.value
    )
    certificado_validade: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    contador_thumbprint: Mapped[str | None] = mapped_column(String(64), nullable=True)
    nfe_nacional_sync_em: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    nfe_nacional_liberada_em: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    api_fonte: Mapped[str | None] = mapped_column(String(30), nullable=True)
    observacoes: Mapped[str | None] = mapped_column(Text, nullable=True)
    ativo: Mapped[bool] = mapped_column(default=True)
    criado_em: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    atualizado_em: Mapped[datetime] = mapped_column(
        DateTime, default=datetime.utcnow, onupdate=datetime.utcnow
    )

    @property
    def cnpj_formatado(self) -> str:
        return formatar_cnpj(self.cnpj)

    @property
    def endereco_completo(self) -> str:
        partes = [
            self.logradouro,
            self.numero,
            self.complemento,
            self.bairro,
            f"{self.municipio}/{self.uf}" if self.municipio else None,
            self.cep,
        ]
        return ", ".join(p for p in partes if p)

    @property
    def eh_panambi(self) -> bool:
        return (self.municipio or "").upper() == "PANAMBI" and (self.uf or "").upper() == "RS"

    @property
    def cadastro_nfse_label(self) -> str:
        if not self.eh_panambi:
            return "Portal Nacional"
        if self.cadastro_economico:
            return self.cadastro_economico
        return "Pendente"

    @property
    def cadastro_nfse_classe(self) -> str:
        if not self.eh_panambi:
            return "status-portal"
        if self.cadastro_economico:
            return "status-ok"
        return "status-alerta"

    @property
    def inscricao_estadual_label(self) -> str:
        return self.inscricao_estadual or "Sem IE"

    @property
    def inscricao_estadual_classe(self) -> str:
        if not self.inscricao_estadual:
            return "status-sem-ie"
        situacao = (self.situacao_inscricao_estadual or "").upper()
        if situacao == "ATIVA":
            return "status-ok"
        if situacao == "INATIVA":
            return "status-alerta"
        return "status-portal"

    @property
    def situacao_inscricao_label(self) -> str:
        if not self.inscricao_estadual:
            return ""
        return self.situacao_inscricao_estadual or "—"

    @property
    def usa_rota_contador(self) -> bool:
        """RS, SC e Panambi usam certificado do contador quando não há certificado da empresa."""
        return (self.uf or "").upper() in ("RS", "SC")

    @property
    def rotas_contador_label(self) -> str:
        if self.eh_panambi:
            return "Panambi (Atende.Net) + RS"
        uf = (self.uf or "").upper()
        if uf == "RS":
            return "RS"
        if uf == "SC":
            return "SC"
        return ""

    @property
    def tem_certificado_vinculado(self) -> bool:
        return self.certificado_status in STATUS_CERTIFICADO_VALIDO

    @property
    def status_certificado_label(self) -> str:
        labels = {
            StatusCertificado.VINCULADO.value: "Vinculado",
            StatusCertificado.NAO_ENCONTRADO.value: "Certificado não encontrado",
            StatusCertificado.VENCIDO.value: "Certificado vencido",
            StatusCertificado.MULTIPLOS.value: "Múltiplos certificados",
        }
        return labels.get(self.certificado_status, self.certificado_status)

    @property
    def status_certificado_classe(self) -> str:
        classes = {
            StatusCertificado.VINCULADO.value: "status-ok",
            StatusCertificado.NAO_ENCONTRADO.value: "status-erro",
            StatusCertificado.VENCIDO.value: "status-alerta",
            StatusCertificado.MULTIPLOS.value: "status-alerta",
        }
        return classes.get(self.certificado_status, "")

    @property
    def nfe_nacional_aplicavel(self) -> bool:
        """Rota nacional NFe exige certificado e-CNPJ da própria empresa."""
        return bool(self.certificado_thumbprint and self.tem_certificado_vinculado)

    @property
    def nfe_nacional_liberada(self) -> bool:
        """Empresas antigas sem data de liberação continuam liberadas."""
        if not self.nfe_nacional_aplicavel:
            return False
        if self.nfe_nacional_liberada_em is None:
            return True
        liberada = ensure_utc(self.nfe_nacional_liberada_em)
        return liberada is not None and utcnow() >= liberada

    @property
    def rota_nacional_label(self) -> str:
        if not self.nfe_nacional_aplicavel:
            return "—"
        if self.nfe_nacional_liberada:
            return "Liberada"
        return "Bloqueada"

    @property
    def rota_nacional_classe(self) -> str:
        if not self.nfe_nacional_aplicavel:
            return ""
        if self.nfe_nacional_liberada:
            return "status-ok"
        return "status-erro"

    @property
    def rota_nacional_titulo(self) -> str:
        if not self.nfe_nacional_aplicavel:
            return "NFe nacional requer certificado e-CNPJ vinculado"
        if self.nfe_nacional_liberada:
            if self.nfe_nacional_sync_em:
                return (
                    f"NSU sincronizado em {self.nfe_nacional_sync_em.strftime('%d/%m/%Y %H:%M')}. "
                    "Consulta NFe nacional liberada."
                )
            return "Consulta NFe nacional liberada"
        if self.nfe_nacional_liberada_em:
            minutos = NFE_NACIONAL_COOLDOWN_SEG // 60
            return (
                f"NFe nacional bloqueada pela SEFAZ até "
                f"{self.nfe_nacional_liberada_em.strftime('%d/%m/%Y %H:%M')} "
                f"(consumo indevido — aguarde ~{minutos} min)."
            )
        return "NFe nacional bloqueada — aguarde liberação"
