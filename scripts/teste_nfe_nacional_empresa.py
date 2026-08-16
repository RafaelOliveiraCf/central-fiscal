"""Teste diagnostico NFe Nacional — analisa docZip, parser e avanco de NSU."""

from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.config import DOCUMENTOS_FISCAIS_DIR, NFE_DIST_DFE_URL, NFE_TP_AMB
from app.database import SessionLocal, init_db
from app.models.captura import DocumentoFiscal, TipoDocumento
from app.models.empresa import Empresa
from app.services.captura.nfe_nacional import _consultar_distdfe, _headers_soap, _obter_nsu
from app.services.captura.utils import (
    codigo_uf_ibge,
    eh_xml_nfe_completo,
    extrair_chave_nfe,
    modelo_da_chave_nfe,
)
from app.services.certificados.mtls import CertificadoMtlsError, cliente_mtls


def _log(msg: str) -> None:
    print(msg, flush=True)


def classificar_doczip(xml_bytes: bytes) -> str:
    amostra = xml_bytes[:8000]
    if b"procEventoNFe" in amostra or b"resEvento" in amostra:
        return "evento"
    if b"resNFe" in amostra and b"nfeProc" not in amostra and b"procNFe" not in amostra:
        return "resNFe_resumo"
    if b"nfeProc" in amostra or b"procNFe" in amostra:
        return "nfeProc_completo"
    if re.search(rb"<NFe\b", amostra):
        return "NFe_sem_proc"
    root_tag = re.search(rb"<(\w+:)?(\w+)", amostra)
    if root_tag:
        return f"outro:{root_tag.group(2).decode(errors='ignore')}"
    return "desconhecido"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--empresa-id", type=int, default=5)
    args = parser.parse_args()

    init_db()
    db = SessionLocal()
    relatorio: dict = {"inicio": datetime.now().isoformat(timespec="seconds")}
    try:
        empresa = db.get(Empresa, args.empresa_id)
        if not empresa:
            _log("Empresa nao encontrada.")
            return 1

        nsu_antes = _obter_nsu(db, empresa.id)
        cuf = codigo_uf_ibge(empresa.uf)
        nfe_banco = db.query(DocumentoFiscal).filter_by(
            empresa_id=empresa.id, tipo=TipoDocumento.NFE.value
        ).count()
        nfce_banco = db.query(DocumentoFiscal).filter_by(
            empresa_id=empresa.id, tipo=TipoDocumento.NFCE.value
        ).count()

        relatorio["empresa"] = {
            "id": empresa.id,
            "razao_social": empresa.razao_social,
            "cnpj": empresa.cnpj,
            "uf": empresa.uf,
            "cuf": cuf,
            "certificado_status": empresa.certificado_status,
        }
        relatorio["nsu_antes"] = nsu_antes
        relatorio["nfe_no_banco"] = nfe_banco
        relatorio["nfce_no_banco"] = nfce_banco
        relatorio["ambiente"] = {"NFE_TP_AMB": NFE_TP_AMB, "url": NFE_DIST_DFE_URL}

        _log("=" * 60)
        _log(f"Empresa: {empresa.razao_social} (id={empresa.id})")
        _log(f"CNPJ: {empresa.cnpj} | UF: {empresa.uf} (cUF={cuf})")
        _log(f"Certificado: {empresa.certificado_status}")
        _log(f"NSU local: {nsu_antes}")
        _log(f"No banco: {nfe_banco} NFe + {nfce_banco} NFC-e (rota nacional/gravadas)")
        _log("=" * 60)

        if not empresa.certificado_thumbprint:
            _log("ERRO: sem certificado vinculado.")
            return 1

        _log("\n[UNICA CONSULTA SOAP] NFe DistDFe Nacional...")
        tipos: dict[str, int] = {}
        docs_detalhe: list[dict] = []
        ignorados_parser = 0
        aceitos_parser = 0

        try:
            with cliente_mtls(empresa.certificado_thumbprint, timeout=90) as client:
                lote = _consultar_distdfe(
                    client,
                    empresa.cnpj,
                    nsu_antes,
                    cuf,
                    _headers_soap(),
                    on_progress=lambda m: _log(f"  {m}"),
                )
        except CertificadoMtlsError as exc:
            relatorio["erro"] = str(exc)
            _log(f"ERRO: {exc}")
            return 1

        for xml in lote.docs:
            tipo = classificar_doczip(xml)
            tipos[tipo] = tipos.get(tipo, 0) + 1
            chave = extrair_chave_nfe(xml)
            completo = eh_xml_nfe_completo(xml)
            if completo and chave:
                aceitos_parser += 1
            else:
                ignorados_parser += 1
            if len(docs_detalhe) < 15:
                docs_detalhe.append({
                    "tipo_xml": tipo,
                    "chave": chave,
                    "modelo": modelo_da_chave_nfe(chave) if chave else None,
                    "aceito_parser": completo and bool(chave),
                    "bytes": len(xml),
                    "inicio": xml[:120].decode("utf-8", errors="replace"),
                })

        relatorio["resposta"] = {
            "cstat": lote.cstat,
            "motivo": lote.motivo,
            "doczip_total": len(lote.docs),
            "ult_nsu": lote.ult_nsu,
            "max_nsu": lote.max_nsu,
            "tipos_doczip": tipos,
            "aceitos_parser": aceitos_parser,
            "ignorados_parser": ignorados_parser,
            "amostra_docs": docs_detalhe,
        }

        _log(f"\ncStat: {lote.cstat} | {lote.motivo}")
        _log(f"docZip na resposta: {len(lote.docs)}")
        _log(f"ultNSU: {lote.ult_nsu} | maxNSU: {lote.max_nsu}")
        _log(f"Tipos no lote: {tipos or '(nenhum docZip)'}")
        _log(f"Parser aceitaria: {aceitos_parser} | ignoraria: {ignorados_parser}")

        if docs_detalhe:
            _log("\nAmostra docZip:")
            for i, d in enumerate(docs_detalhe[:8], 1):
                _log(
                    f"  {i}. {d['tipo_xml']} | chave={d['chave'] or '?'} "
                    f"| aceito={d['aceito_parser']}"
                )

        nsu_depois = _obter_nsu(db, empresa.id)
        relatorio["nsu_depois"] = nsu_depois

        _log("\n" + "=" * 60)
        _log("INTERPRETACAO NSU vs NOTAS NO BANCO")
        _log("  - O NSU NAO e contador de notas salvas.")
        _log("  - E posicao na fila nacional de DF-e (XML completo, resumo, evento...).")
        _log("  - A SEFAZ devolve ultNSU em TODA resposta (137 ou 138).")
        _log("  - O sistema SALVA apenas nfeProc/XML completo (mod 55).")
        _log("  - resNFe, eventos e cancelamentos AVANCAM o NSU mas NAO viram arquivo.")
        if int(nsu_antes or 0) > 0 and nfe_banco == 0:
            _log(
                f"  - NSU {int(nsu_antes)} com 0 NFe no banco: fila ja consumida "
                "com itens nao-completos OU sync anterior sem XML completo."
            )
        _log("=" * 60)

        out = ROOT / "scripts" / f"teste_nfe_nacional_empresa_{empresa.id}.json"
        out.write_text(json.dumps(relatorio, ensure_ascii=False, indent=2), encoding="utf-8")
        _log(f"\nRelatorio: {out}")
    finally:
        db.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
