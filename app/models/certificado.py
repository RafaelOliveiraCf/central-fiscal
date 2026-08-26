from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class CertificadoCache(Base):
    """Cache local dos certificados detectados no repositório Windows."""

    __tablename__ = "certificados_cache"
    __table_args__ = (
        UniqueConstraint("usuario_id", "thumbprint", name="uq_certificados_usuario_thumbprint"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    usuario_id: Mapped[int | None] = mapped_column(
        ForeignKey("usuarios.id"), index=True, nullable=True
    )
    thumbprint: Mapped[str] = mapped_column(String(64), index=True)
    subject: Mapped[str] = mapped_column(String(500))
    cnpj_cpf: Mapped[str | None] = mapped_column(String(14), index=True, nullable=True)
    tipo: Mapped[str] = mapped_column(String(20))  # cnpj, cpf, desconhecido
    papel: Mapped[str] = mapped_column(String(20), default="empresa")
    e_contador: Mapped[bool] = mapped_column(Boolean, default=False)
    valido_de: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    valido_ate: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    vencido: Mapped[bool] = mapped_column(default=False)
    atualizado_em: Mapped[datetime] = mapped_column(
        DateTime, default=datetime.utcnow, onupdate=datetime.utcnow
    )
