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
        connect_args={"sslmode": "require", "connect_timeout": 15},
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
    elif _is_postgres:
        _migrate_postgres()
    seed_usuario_admin()
    backfill_usuario_id()


def seed_usuario_admin():
    """Garante usuário administrador inicial no banco compartilhado (nuvem)."""
    from app.config import RUNTIME_MODE
    from app.models.usuario import Usuario
    from app.services.auth.passwords import (
        LOGIN_ADMIN_INICIAL,
        SENHA_ADMIN_INICIAL,
        hash_senha,
    )

    if RUNTIME_MODE != "cloud":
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


def backfill_usuario_id():
    """Associa registros legados (sem usuario_id) ao administrador inicial."""
    from app.models.certificado import CertificadoCache
    from app.models.configuracao import ConfiguracaoPanambi
    from app.models.empresa import Empresa
    from app.models.usuario import Usuario
    from app.services.auth.passwords import LOGIN_ADMIN_INICIAL

    db = SessionLocal()
    try:
        admin = db.query(Usuario).filter_by(login=LOGIN_ADMIN_INICIAL).first()
        if not admin:
            return
        uid = admin.id
        db.query(Empresa).filter(Empresa.usuario_id.is_(None)).update(
            {Empresa.usuario_id: uid}, synchronize_session=False
        )
        db.query(CertificadoCache).filter(CertificadoCache.usuario_id.is_(None)).update(
            {CertificadoCache.usuario_id: uid}, synchronize_session=False
        )
        db.query(ConfiguracaoPanambi).filter(ConfiguracaoPanambi.usuario_id.is_(None)).update(
            {ConfiguracaoPanambi.usuario_id: uid}, synchronize_session=False
        )
        db.commit()
    except Exception:
        db.rollback()
    finally:
        db.close()


def _migrate_postgres():
    """Migrações idempotentes para PostgreSQL (Supabase)."""
    from sqlalchemy import text

    statements = [
        "ALTER TABLE empresas ADD COLUMN IF NOT EXISTS usuario_id INTEGER REFERENCES usuarios(id)",
        "ALTER TABLE certificados_cache ADD COLUMN IF NOT EXISTS usuario_id INTEGER REFERENCES usuarios(id)",
        "ALTER TABLE configuracao_panambi ADD COLUMN IF NOT EXISTS usuario_id INTEGER REFERENCES usuarios(id)",
        "CREATE INDEX IF NOT EXISTS ix_empresas_usuario_id ON empresas (usuario_id)",
        "CREATE INDEX IF NOT EXISTS ix_certificados_cache_usuario_id ON certificados_cache (usuario_id)",
        "CREATE INDEX IF NOT EXISTS ix_configuracao_panambi_usuario_id ON configuracao_panambi (usuario_id)",
        "ALTER TABLE certificados_cache ALTER COLUMN tipo TYPE VARCHAR(20)",
    ]
    with engine.connect() as conn:
        for stmt in statements:
            try:
                conn.execute(text(stmt))
                conn.commit()
            except Exception:
                conn.rollback()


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

        for stmt in (
            "ALTER TABLE empresas ADD COLUMN usuario_id INTEGER REFERENCES usuarios(id)",
            "ALTER TABLE certificados_cache ADD COLUMN usuario_id INTEGER REFERENCES usuarios(id)",
            "ALTER TABLE configuracao_panambi ADD COLUMN usuario_id INTEGER REFERENCES usuarios(id)",
        ):
            try:
                conn.execute(text(stmt))
                conn.commit()
            except Exception:
                conn.rollback()
