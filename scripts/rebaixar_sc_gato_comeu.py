"""Zera NSUs SC e re-captura NFe/NFC-e salvando XML, PDF e registro no banco."""

from __future__ import annotations



import sys

from pathlib import Path



ROOT = Path(__file__).resolve().parent.parent

sys.path.insert(0, str(ROOT))



from app.config import DOCUMENTOS_FISCAIS_DIR

from app.database import SessionLocal, init_db

from app.models.captura import DocumentoFiscal, NsuControle, TipoDocumento

from app.models.empresa import Empresa

from app.services.captura import nfe_sc_contador, nfce_sc_contador

from app.services.captura.persistencia import persistir_documento_capturado

from app.services.certificados.windows import obter_certificados_contador



EMPRESA_ID = 2

TIPOS_NSU_SC = ("nfe_sc_1", "nfe_sc_3", "nfce_sc_1", "nfce_sc_3")

NSU_ZERADO = "0" * 15





def zerar_nsus_sc(db, empresa_id: int) -> None:

    for tipo in TIPOS_NSU_SC:

        reg = (

            db.query(NsuControle)

            .filter_by(empresa_id=empresa_id, tipo_documento=tipo)

            .first()

        )

        if reg:

            reg.ultimo_nsu = NSU_ZERADO

        else:

            db.add(

                NsuControle(

                    empresa_id=empresa_id,

                    tipo_documento=tipo,

                    ultimo_nsu=NSU_ZERADO,

                )

            )

    db.commit()

    print("NSUs SC zerados:", ", ".join(TIPOS_NSU_SC))





def chaves_nfe_existentes(db, empresa_id: int) -> set[str]:

    chaves: set[str] = set()

    for doc in db.query(DocumentoFiscal).filter(

        DocumentoFiscal.empresa_id == empresa_id,

        DocumentoFiscal.tipo.in_((TipoDocumento.NFE.value, TipoDocumento.NFCE.value)),

    ):

        if doc.caminho_xml and (DOCUMENTOS_FISCAIS_DIR / doc.caminho_xml).is_file():

            chaves.add(doc.chave_acesso)

    return chaves





def main() -> int:

    init_db()

    db = SessionLocal()

    try:

        empresa = db.get(Empresa, EMPRESA_ID)

        if not empresa:

            print("Empresa não encontrada.")

            return 1

        contadores = obter_certificados_contador(db)

        if not contadores:

            print("Sem certificado de contador.")

            return 1

        thumbprint = contadores[0].thumbprint



        zerar_nsus_sc(db, empresa.id)

        chaves = chaves_nfe_existentes(db, empresa.id)

        print(f"Chaves NFe/NFC-e já no disco: {len(chaves)}")



        salvos = 0

        pdfs = 0

        pulados = 0

        docs_existentes = {

            d.chave_acesso: d

            for d in db.query(DocumentoFiscal).filter_by(empresa_id=empresa.id).all()

        }



        def on_doc(doc) -> None:

            nonlocal salvos, pdfs

            try:

                resultado = persistir_documento_capturado(

                    db,

                    empresa,

                    doc,

                    thumbprint=thumbprint,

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

            mod = doc.chave_acesso[20:22] if len(doc.chave_acesso) >= 22 else "?"

            pdf_tag = " +PDF" if resultado.pdf_gerado else ""

            print(f"  + [{mod}] nº {doc.numero or '?'}{pdf_tag} — {doc.chave_acesso[:16]}…")



        def on_pulado(_c=None) -> None:

            nonlocal pulados

            pulados += 1



        def on_progress(msg: str) -> None:

            print(msg)



        print(f"\nCapturando NFe SC — {empresa.razao_social}")

        nfe_sc_contador.capturar_nfe_sc_empresa(

            db, empresa, "", thumbprint, chaves,

            on_progress=on_progress, on_documento=on_doc, on_pulado=on_pulado,

        )

        print(f"\nCapturando NFC-e SC — {empresa.razao_social}")

        nfce_sc_contador.capturar_nfce_sc_empresa(

            db, empresa, "", thumbprint, chaves,

            on_progress=on_progress, on_documento=on_doc, on_pulado=on_pulado,

        )



        total = db.query(DocumentoFiscal).filter(

            DocumentoFiscal.empresa_id == empresa.id,

            DocumentoFiscal.tipo.in_((TipoDocumento.NFE.value, TipoDocumento.NFCE.value)),

        ).count()

        print(

            f"\nConcluído: {salvos} XML(s), {pdfs} PDF(s), {pulados} pulados, "

            f"{total} NFe/NFC-e no banco."

        )

    finally:

        db.close()

    return 0





if __name__ == "__main__":

    raise SystemExit(main())

