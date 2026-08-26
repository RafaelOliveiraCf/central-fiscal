"""Operações de gestão de empresas."""

from sqlalchemy.orm import Session

from app.models.empresa import Empresa
from app.services.auth.scope import empresas_query, obter_empresa


def excluir_empresas(db: Session, empresa_ids: list[int]) -> int:
    """Remove empresas do cadastro (soft delete). Retorna quantidade removida."""
    if not empresa_ids:
        return 0

    ids_unicos = list({int(i) for i in empresa_ids if i})
    removidas = (
        empresas_query(db)
        .filter(Empresa.id.in_(ids_unicos))
        .update({Empresa.ativo: False}, synchronize_session=False)
    )
    db.commit()
    return removidas


def excluir_empresa(db: Session, empresa_id: int) -> bool:
    empresa = obter_empresa(db, empresa_id)
    if not empresa:
        return False
    empresa.ativo = False
    db.commit()
    return True
