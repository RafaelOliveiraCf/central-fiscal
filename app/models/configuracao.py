"""Configurações do escritório (interface — sem editar .env)."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class ConfiguracaoPanambi(Base):
    """Credenciais Atende.Net para NFSe de Panambi/RS (uma por instalação)."""

    __tablename__ = "configuracao_panambi"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)
    username: Mapped[str] = mapped_column(String(120), default="")
    password: Mapped[str] = mapped_column(String(255), default="")
    cadastro: Mapped[str] = mapped_column(String(50), default="")
    serie: Mapped[str] = mapped_column(String(10), default="1")
    atualizado_em: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
