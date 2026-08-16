"""Gera ou realinha PDFs (DANFSe / DANFe / DACTe) ao lado do XML no disco."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.config import DOCUMENTOS_FISCAIS_DIR
from app.database import SessionLocal, init_db
from app.models.captura import DocumentoFiscal
from app.models.empresa import Empresa
from app.services.captura.persistencia import (
    TIPOS_COM_PDF,
    pdf_alinhado_com_xml,
    realinhar_pdf_registro,
)


def main() -> None:
    init_db()
    db = SessionLocal()
    try:
        empresas = {e.id: e for e in db.query(Empresa).filter_by(ativo=True).all()}
        registros = (
            db.query(DocumentoFiscal)
            .filter(DocumentoFiscal.tipo.in_(list(TIPOS_COM_PDF)))
            .order_by(DocumentoFiscal.id)
            .all()
        )
        gerados = 0
        falhas = 0
        for reg in registros:
            empresa = empresas.get(reg.empresa_id)
            if not empresa or not reg.caminho_xml:
                continue
            xml_path = DOCUMENTOS_FISCAIS_DIR / reg.caminho_xml
            if not xml_path.is_file():
                continue
            if pdf_alinhado_com_xml(reg):
                continue
            try:
                xml_bytes = xml_path.read_bytes()
            except OSError:
                falhas += 1
                continue
            if realinhar_pdf_registro(reg, empresa, xml_bytes=xml_bytes):
                gerados += 1
                db.commit()
                if gerados % 25 == 0:
                    print(f"… {gerados} PDF(s) gerados", flush=True)
            else:
                falhas += 1
        db.commit()
        print(f"Concluído: {gerados} PDF(s) gerados/realinhados, {falhas} falha(s).")
    finally:
        db.close()


if __name__ == "__main__":
    main()
