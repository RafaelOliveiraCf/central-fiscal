"""Operações de gestão de empresas."""

from sqlalchemy.orm import Session

from app.models.empresa import Empresa


def excluir_empresas(db: Session, empresa_ids: list[int]) -> int:
    """Remove empresas do cadastro (soft delete). Retorna quantidade removida."""
    if not empresa_ids:
        return 0

    ids_unicos = list({int(i) for i in empresa_ids if i})
    removidas = (
        db.query(Empresa)
        .filter(Empresa.id.in_(ids_unicos), Empresa.ativo.is_(True))
        .update({Empresa.ativo: False}, synchronize_session=False)
    )
    db.commit()
    return removidas


def excluir_empresa(db: Session, empresa_id: int) -> bool:
    empresa = db.query(Empresa).filter_by(id=empresa_id, ativo=True).first()
    if not empresa:
        return False
    empresa.ativo = False
    db.commit()
    return True
