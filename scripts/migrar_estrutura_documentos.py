"""Migra XML/PDF do layout antigo para {empresa}/{ano}/{mês}/{modelo}/{papel}/."""

from __future__ import annotations

import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.config import DOCUMENTOS_FISCAIS_DIR
from app.database import SessionLocal
from app.models.captura import DocumentoFiscal
from app.models.empresa import Empresa
from app.services.captura.storage import (
    _MODELOS,
    caminho_relativo,
    diretorio_pdf,
    diretorio_xml,
)

_PAPEIS = {"prestador", "tomador"}


def _ja_migrado(caminho_rel: str | None) -> bool:
    if not caminho_rel:
        return True
    partes = Path(caminho_rel).parts
    if len(partes) < 4:
        return False
    return partes[3] in set(_MODELOS.values()) | {"Outros"}


def _mover_arquivo(origem: Path, destino: Path) -> bool:
    if not origem.is_file():
        return destino.is_file()
    destino.parent.mkdir(parents=True, exist_ok=True)
    if destino.is_file():
        origem.unlink(missing_ok=True)
        return True
    shutil.move(str(origem), str(destino))
    return True


def _limpar_pastas_vazias(base: Path) -> int:
    removidas = 0
    if not base.is_dir():
        return 0
    for pasta in sorted(base.rglob("*"), key=lambda p: len(p.parts), reverse=True):
        if pasta.is_dir():
            try:
                pasta.rmdir()
                removidas += 1
            except OSError:
                pass
    return removidas


def main() -> None:
    db = SessionLocal()
    movidos_xml = 0
    movidos_pdf = 0
    atualizados = 0
    sem_arquivo = 0
    ja_ok = 0

    try:
        empresas = {e.id: e for e in db.query(Empresa).all()}
        registros = db.query(DocumentoFiscal).order_by(DocumentoFiscal.id).all()

        for reg in registros:
            empresa = empresas.get(reg.empresa_id)
            if not empresa:
                continue

            nome = empresa.razao_social
            competencia = reg.competencia
            tipo = reg.tipo
            papel = reg.papel or "tomador"
            chave = reg.chave_acesso
            alterado = False

            if reg.caminho_xml and not _ja_migrado(reg.caminho_xml):
                destino_xml = (
                    diretorio_xml(nome, competencia, tipo, papel) / f"{chave}.xml"
                )
                origem_xml = DOCUMENTOS_FISCAIS_DIR / reg.caminho_xml
                if _mover_arquivo(origem_xml, destino_xml):
                    reg.caminho_xml = caminho_relativo(destino_xml)
                    movidos_xml += 1
                    alterado = True
                else:
                    sem_arquivo += 1
            elif reg.caminho_xml and _ja_migrado(reg.caminho_xml):
                ja_ok += 1

            if reg.caminho_pdf and not _ja_migrado(reg.caminho_pdf):
                destino_pdf = (
                    diretorio_pdf(nome, competencia, tipo, papel) / f"{chave}.pdf"
                )
                origem_pdf = DOCUMENTOS_FISCAIS_DIR / reg.caminho_pdf
                if _mover_arquivo(origem_pdf, destino_pdf):
                    reg.caminho_pdf = caminho_relativo(destino_pdf)
                    movidos_pdf += 1
                    alterado = True
                else:
                    sem_arquivo += 1

            if alterado:
                atualizados += 1
                db.commit()

        db.commit()
        pastas_removidas = _limpar_pastas_vazias(DOCUMENTOS_FISCAIS_DIR)

        print(f"Registros no banco: {len(registros)}")
        print(f"Registros atualizados: {atualizados}")
        print(f"XML movidos: {movidos_xml}")
        print(f"PDF movidos: {movidos_pdf}")
        print(f"Já no layout novo: {ja_ok}")
        print(f"Arquivos ausentes: {sem_arquivo}")
        print(f"Pastas vazias removidas: {pastas_removidas}")
    finally:
        db.close()


if __name__ == "__main__":
    main()
