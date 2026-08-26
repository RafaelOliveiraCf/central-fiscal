"""Configurações do escritório (interface — sem editar .env)."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class ConfiguracaoPanambi(Base):
    """Credenciais Atende.Net para NFSe de Panambi/RS (por usuário)."""

    __tablename__ = "configuracao_panambi"
    __table_args__ = (UniqueConstraint("usuario_id", name="uq_configuracao_panambi_usuario"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    usuario_id: Mapped[int | None] = mapped_column(
        ForeignKey("usuarios.id"), index=True, nullable=True
    )
    username: Mapped[str] = mapped_column(String(120), default="")
    password: Mapped[str] = mapped_column(String(255), default="")
    cadastro: Mapped[str] = mapped_column(String(50), default="")
    serie: Mapped[str] = mapped_column(String(10), default="1")
    atualizado_em: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
