from __future__ import annotations

from datetime import datetime
from enum import Enum

from sqlalchemy import DateTime, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base


class TipoDocumento(str, Enum):
    NFSE = "nfse"
    NFSE_PANAMBI = "nfse_panambi"
    # Tipo armazenado em documentos_fiscais (não é rota de captura na UI)
    NFE = "nfe"
    NFCE = "nfce"
    CTE = "cte"
    # Rotas de captura NFe (selecionáveis separadamente)
    NFE_NACIONAL = "nfe_nacional"
    NFE_RS = "nfe_rs"
    NFE_SC = "nfe_sc"


class PapelNota(str, Enum):
    PRESTADOR = "prestador"
    TOMADOR = "tomador"


class StatusJob(str, Enum):
    PENDENTE = "pendente"
    EXECUTANDO = "executando"
    PAUSADO = "pausado"
    CONCLUIDO = "concluido"
    CANCELADO = "cancelado"
    ERRO = "erro"


class StatusEmpresaCaptura(str, Enum):
    PENDENTE = "pendente"
    EM_ANDAMENTO = "em_andamento"
    CONCLUIDA = "concluida"
    ERRO = "erro"
    SEM_CERTIFICADO = "sem_certificado"
    VIA_CONTADOR = "via_contador"
    PULADA = "pulada"


class CapturaJob(Base):
    __tablename__ = "captura_jobs"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    competencia: Mapped[str] = mapped_column(String(7), index=True)  # MM/AAAA
    tipos_documento: Mapped[str] = mapped_column(String(50))  # nfse,nfe,cte
    status: Mapped[str] = mapped_column(String(20), default=StatusJob.PENDENTE.value, index=True)
    total_empresas: Mapped[int] = mapped_column(Integer, default=0)
    empresas_concluidas: Mapped[int] = mapped_column(Integer, default=0)
    total_notas: Mapped[int] = mapped_column(Integer, default=0)
    total_xml: Mapped[int] = mapped_column(Integer, default=0)
    total_pdf: Mapped[int] = mapped_column(Integer, default=0)
    total_erros: Mapped[int] = mapped_column(Integer, default=0)
    total_puladas: Mapped[int] = mapped_column(Integer, default=0)
    mensagem: Mapped[str | None] = mapped_column(Text, nullable=True)
    criado_em: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    iniciado_em: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    finalizado_em: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    itens: Mapped[list["CapturaEmpresaItem"]] = relationship(
        back_populates="job", cascade="all, delete-orphan"
    )


class CapturaEmpresaItem(Base):
    __tablename__ = "captura_empresa_itens"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    job_id: Mapped[int] = mapped_column(ForeignKey("captura_jobs.id"), index=True)
    empresa_id: Mapped[int] = mapped_column(ForeignKey("empresas.id"), index=True)
    status: Mapped[str] = mapped_column(
        String(20), default=StatusEmpresaCaptura.PENDENTE.value, index=True
    )
    notas_baixadas: Mapped[int] = mapped_column(Integer, default=0)
    xml_baixados: Mapped[int] = mapped_column(Integer, default=0)
    pdf_baixados: Mapped[int] = mapped_column(Integer, default=0)
    progresso_detalhe: Mapped[str | None] = mapped_column(Text, nullable=True)
    mensagem: Mapped[str | None] = mapped_column(Text, nullable=True)
    atualizado_em: Mapped[datetime] = mapped_column(
        DateTime, default=datetime.utcnow, onupdate=datetime.utcnow
    )

    job: Mapped["CapturaJob"] = relationship(back_populates="itens")


class DocumentoFiscal(Base):
    __tablename__ = "documentos_fiscais"
    __table_args__ = (
        UniqueConstraint("empresa_id", "chave_acesso", name="uq_empresa_chave"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    empresa_id: Mapped[int] = mapped_column(ForeignKey("empresas.id"), index=True)
    job_id: Mapped[int | None] = mapped_column(ForeignKey("captura_jobs.id"), nullable=True)
    tipo: Mapped[str] = mapped_column(String(10), index=True)
    papel: Mapped[str] = mapped_column(
        String(12), default=PapelNota.TOMADOR.value, index=True
    )
    chave_acesso: Mapped[str] = mapped_column(String(60), index=True)
    competencia: Mapped[str] = mapped_column(String(7), index=True)
    numero: Mapped[str | None] = mapped_column(String(30), nullable=True)
    data_emissao: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    caminho_xml: Mapped[str | None] = mapped_column(String(500), nullable=True)
    caminho_pdf: Mapped[str | None] = mapped_column(String(500), nullable=True)
    criado_em: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class NsuControle(Base):
    __tablename__ = "nsu_controle"
    __table_args__ = (
        UniqueConstraint("empresa_id", "tipo_documento", name="uq_empresa_tipo_nsu"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    empresa_id: Mapped[int] = mapped_column(ForeignKey("empresas.id"), index=True)
    tipo_documento: Mapped[str] = mapped_column(String(10))
    ultimo_nsu: Mapped[str] = mapped_column(String(20), default="0")
    atualizado_em: Mapped[datetime] = mapped_column(
        DateTime, default=datetime.utcnow, onupdate=datetime.utcnow
    )


class NfeCienciaRegistrada(Base):
    """Chaves com Ciência da Operação (210210) já enviada à SEFAZ."""

    __tablename__ = "nfe_ciencia_registrada"
    __table_args__ = (
        UniqueConstraint("empresa_id", "chave_acesso", name="uq_empresa_chave_ciencia"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    empresa_id: Mapped[int] = mapped_column(ForeignKey("empresas.id"), index=True)
    chave_acesso: Mapped[str] = mapped_column(String(44), index=True)
    cstat: Mapped[str | None] = mapped_column(String(10), nullable=True)
    registrado_em: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
