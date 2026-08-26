from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, sessionmaker

from app.config import DATABASE_URL

_is_sqlite = DATABASE_URL.startswith("sqlite")
_is_postgres = DATABASE_URL.startswith("postgresql")

_connect_args: dict = {}
if _is_sqlite:
    _connect_args["check_same_thread"] = False

_engine_kwargs: dict = {"connect_args": _connect_args, "echo": False}
if _is_postgres:
    _engine_kwargs.update(
        pool_pre_ping=True,
        pool_size=5,
        max_overflow=10,
        connect_args={"sslmode": "require"},
    )

engine = create_engine(DATABASE_URL, **_engine_kwargs)

SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)


class Base(DeclarativeBase):
    pass


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def init_db():
    from app.models import captura, certificado, configuracao, empresa, usuario  # noqa: F401

    Base.metadata.create_all(bind=engine)
    if _is_sqlite:
        _migrate()
    seed_usuario_admin()


def seed_usuario_admin():
    """Garante usuário administrador inicial no banco compartilhado (nuvem)."""
    from app.config import RUNTIME_MODE
    from app.models.usuario import Usuario
    from app.services.auth.passwords import (
        LOGIN_ADMIN_INICIAL,
        SENHA_ADMIN_INICIAL,
        hash_senha,
    )

    if RUNTIME_MODE not in ("cloud", "agent", "full"):
        return

    db = SessionLocal()
    try:
        if db.query(Usuario).filter_by(login=LOGIN_ADMIN_INICIAL).first():
            return
        db.add(
            Usuario(
                login=LOGIN_ADMIN_INICIAL,
                nome="Rafael",
                senha_hash=hash_senha(SENHA_ADMIN_INICIAL),
                admin=True,
                ativo=True,
            )
        )
        db.commit()
    except Exception:
        db.rollback()
    finally:
        db.close()


def _migrate():
    """Migrações leves para bancos SQLite já existentes."""
    if not _is_sqlite:
        return
    from sqlalchemy import text

    with engine.connect() as conn:
        try:
            conn.execute(text("ALTER TABLE certificados_cache ADD COLUMN e_contador BOOLEAN DEFAULT 0"))
            conn.commit()
        except Exception:
            conn.rollback()

        try:
            conn.execute(text("UPDATE certificados_cache SET e_contador = 0 WHERE e_contador IS NULL"))
            conn.execute(
                text(
                    "UPDATE certificados_cache SET papel = 'empresa' "
                    "WHERE tipo = 'cnpj' AND (e_contador = 0 OR e_contador IS NULL)"
                )
            )
            conn.execute(
                text(
                    "UPDATE certificados_cache SET papel = 'pessoa_fisica' "
                    "WHERE tipo = 'cpf' AND (e_contador = 0 OR e_contador IS NULL)"
                )
            )
            conn.commit()
        except Exception:
            conn.rollback()

        try:
            conn.execute(
                text(
                    "ALTER TABLE documentos_fiscais ADD COLUMN papel VARCHAR(12) DEFAULT 'tomador'"
                )
            )
            conn.commit()
        except Exception:
            conn.rollback()

        try:
            conn.execute(
                text(
                    "CREATE TABLE IF NOT EXISTS configuracao_panambi ("
                    "id INTEGER PRIMARY KEY, "
                    "username VARCHAR(120) DEFAULT '', "
                    "password VARCHAR(255) DEFAULT '', "
                    "cadastro VARCHAR(50) DEFAULT '', "
                    "serie VARCHAR(10) DEFAULT '1', "
                    "atualizado_em DATETIME)"
                )
            )
            conn.commit()
        except Exception:
            conn.rollback()

        try:
            conn.execute(
                text("UPDATE documentos_fiscais SET papel = 'tomador' WHERE papel IS NULL")
            )
            conn.commit()
        except Exception:
            conn.rollback()

        try:
            conn.execute(
                text("ALTER TABLE empresas ADD COLUMN cadastro_economico VARCHAR(20)")
            )
            conn.commit()
        except Exception:
            conn.rollback()

        try:
            conn.execute(text("ALTER TABLE empresas ADD COLUMN nfse_serie VARCHAR(10)"))
            conn.commit()
        except Exception:
            conn.rollback()

        try:
            conn.execute(
                text("ALTER TABLE empresas ADD COLUMN inscricao_estadual VARCHAR(20)")
            )
            conn.commit()
        except Exception:
            conn.rollback()

        try:
            conn.execute(
                text(
                    "ALTER TABLE captura_empresa_itens ADD COLUMN progresso_detalhe TEXT"
                )
            )
            conn.commit()
        except Exception:
            conn.rollback()

        try:
            conn.execute(
                text("ALTER TABLE empresas ADD COLUMN contador_thumbprint VARCHAR(64)")
            )
            conn.commit()
        except Exception:
            conn.rollback()

        try:
            conn.execute(
                text(
                    "CREATE TABLE IF NOT EXISTS nfe_ciencia_registrada ("
                    "id INTEGER PRIMARY KEY AUTOINCREMENT, "
                    "empresa_id INTEGER NOT NULL REFERENCES empresas(id), "
                    "chave_acesso VARCHAR(44) NOT NULL, "
                    "cstat VARCHAR(10), "
                    "registrado_em DATETIME, "
                    "CONSTRAINT uq_empresa_chave_ciencia UNIQUE (empresa_id, chave_acesso)"
                    ")"
                )
            )
            conn.commit()
        except Exception:
            conn.rollback()

        try:
            conn.execute(
                text("ALTER TABLE empresas ADD COLUMN nfe_nacional_sync_em DATETIME")
            )
            conn.commit()
        except Exception:
            conn.rollback()

        try:
            conn.execute(
                text("ALTER TABLE empresas ADD COLUMN nfe_nacional_liberada_em DATETIME")
            )
            conn.commit()
        except Exception:
            conn.rollback()
