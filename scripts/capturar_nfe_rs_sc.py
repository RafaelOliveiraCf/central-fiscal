"""Captura NFe/NFC-e via rota RS ou SC (certificado do contador) — CLI."""



from __future__ import annotations



import argparse

import sys

from pathlib import Path



ROOT = Path(__file__).resolve().parent.parent

if str(ROOT) not in sys.path:

    sys.path.insert(0, str(ROOT))



from app.config import DOCUMENTOS_FISCAIS_DIR

from app.database import SessionLocal, init_db

from app.models.captura import DocumentoFiscal, TipoDocumento

from app.models.empresa import Empresa

from app.services.captura import nfe_rs_contador, nfe_sc_contador, nfce_sc_contador

from app.services.captura.persistencia import persistir_documento_capturado

from app.services.certificados.windows import obter_certificado_contador





def main() -> int:

    parser = argparse.ArgumentParser(

        description="Captura NFe/NFC-e RS ou SC via certificado do contador"

    )

    parser.add_argument("--empresa-id", type=int, required=True)

    parser.add_argument("--competencia", default="", help="MM/AAAA (fallback de pasta)")

    args = parser.parse_args()



    init_db()

    db = SessionLocal()

    try:

        empresa = db.get(Empresa, args.empresa_id)

        if not empresa:

            print(f"Empresa {args.empresa_id} não encontrada.")

            return 1



        uf = (empresa.uf or "").upper()

        if uf not in ("RS", "SC"):

            print(f"Empresa {empresa.razao_social} não é RS/SC (UF={uf or '?'}).")

            return 1



        contador = obter_certificado_contador(db)

        if not contador:

            print("Nenhum certificado do contador marcado. Use a aba Certificados.")

            return 1



        chaves: set[str] = set()

        for doc in db.query(DocumentoFiscal).filter(

            DocumentoFiscal.empresa_id == empresa.id,

            DocumentoFiscal.tipo.in_((TipoDocumento.NFE.value, TipoDocumento.NFCE.value)),

        ):

            if doc.caminho_xml and (DOCUMENTOS_FISCAIS_DIR / doc.caminho_xml).is_file():

                chaves.add(doc.chave_acesso)



        docs_existentes = {

            d.chave_acesso: d

            for d in db.query(DocumentoFiscal).filter_by(empresa_id=empresa.id).all()

        }

        salvos = 0

        pdfs = 0



        def on_doc(doc) -> None:

            nonlocal salvos, pdfs

            try:

                resultado = persistir_documento_capturado(

                    db,

                    empresa,

                    doc,

                    competencia_fallback=args.competencia or None,

                    thumbprint=contador.thumbprint,

                    existente=docs_existentes.get(doc.chave_acesso),

                )

            except ValueError as exc:

                print(f"  ! {exc}")

                return

            docs_existentes[doc.chave_acesso] = resultado.registro

            db.commit()

            salvos += 1

            if resultado.pdf_gerado:

                pdfs += 1

            pdf_tag = " +PDF" if resultado.pdf_gerado else ""

            print(f"  + {doc.chave_acesso[:12]}… nº {doc.numero or '?'}{pdf_tag}")



        def on_progress(msg: str) -> None:

            print(msg)



        if uf == "RS":

            print(f"Capturando NFe/NFC-e RS — {empresa.razao_social}")

            nfe_rs_contador.capturar_nfe_rs_empresa(

                db,

                empresa,

                args.competencia,

                contador.thumbprint,

                chaves,

                on_progress=on_progress,

                on_documento=on_doc,

            )

        else:

            print(f"Capturando NFe SC — {empresa.razao_social}")

            nfe_sc_contador.capturar_nfe_sc_empresa(

                db,

                empresa,

                args.competencia,

                contador.thumbprint,

                chaves,

                on_progress=on_progress,

                on_documento=on_doc,

            )

            print(f"Capturando NFC-e SC — {empresa.razao_social}")

            nfce_sc_contador.capturar_nfce_sc_empresa(

                db,

                empresa,

                args.competencia,

                contador.thumbprint,

                chaves,

                on_progress=on_progress,

                on_documento=on_doc,

            )



        print(f"Concluído: {salvos} documento(s), {pdfs} PDF(s).")

    finally:

        db.close()

    return 0





if __name__ == "__main__":

    raise SystemExit(main())

