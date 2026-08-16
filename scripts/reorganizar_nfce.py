"""Move NFC-e (mod. 65) de pasta NFe para NFCe no disco e no banco."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.config import DOCUMENTOS_FISCAIS_DIR
from app.database import SessionLocal, init_db
from app.models.captura import DocumentoFiscal, TipoDocumento
from app.models.empresa import Empresa
from app.services.captura.storage import caminho_relativo, salvar_pdf, salvar_xml
from app.services.captura.utils import modelo_da_chave_nfe, tipo_fiscal_por_chave


def main() -> int:
    init_db()
    db = SessionLocal()
    try:
        empresas = {e.id: e for e in db.query(Empresa).all()}
        docs = db.query(DocumentoFiscal).order_by(DocumentoFiscal.id).all()
        movidos = 0
        for doc in docs:
            if modelo_da_chave_nfe(doc.chave_acesso) != "65":
                continue
            empresa = empresas.get(doc.empresa_id)
            if not empresa or not doc.caminho_xml:
                continue
            tipo_doc = tipo_fiscal_por_chave(doc.chave_acesso, doc.tipo)
            caminho_atual = DOCUMENTOS_FISCAIS_DIR / doc.caminho_xml
            if not caminho_atual.is_file():
                print(f"  ! arquivo ausente: {doc.caminho_xml}")
                continue
            destino_esperado = f"\\NFCe\\"
            if tipo_doc == TipoDocumento.NFCE.value and destino_esperado in doc.caminho_xml.replace("/", "\\"):
                doc.tipo = tipo_doc
                continue
            xml_bytes = caminho_atual.read_bytes()
            novo_xml = salvar_xml(
                empresa.razao_social,
                doc.competencia,
                doc.chave_acesso,
                xml_bytes,
                doc.papel,
                tipo_doc,
            )
            novo_pdf = None
            if doc.caminho_pdf:
                pdf_atual = DOCUMENTOS_FISCAIS_DIR / doc.caminho_pdf
                if pdf_atual.is_file():
                    novo_pdf = salvar_pdf(
                        empresa.razao_social,
                        doc.competencia,
                        doc.chave_acesso,
                        pdf_atual.read_bytes(),
                        doc.papel,
                        tipo_doc,
                    )
                    pdf_atual.unlink(missing_ok=True)
            if caminho_atual != novo_xml:
                caminho_atual.unlink(missing_ok=True)
            doc.tipo = tipo_doc
            doc.caminho_xml = caminho_relativo(novo_xml)
            doc.caminho_pdf = caminho_relativo(novo_pdf) if novo_pdf else doc.caminho_pdf
            movidos += 1
            print(f"  NFCe {doc.competencia} — {doc.chave_acesso[:12]}…")
        db.commit()
        print(f"\nReorganizados: {movidos} NFC-e(s)")
    finally:
        db.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
