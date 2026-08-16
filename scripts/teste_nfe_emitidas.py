"""Teste rota NFe nacional — classifica emitidas vs recebidas no lote."""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.database import SessionLocal, init_db
from app.models.captura import DocumentoFiscal, TipoDocumento
from app.models.empresa import Empresa, limpar_cnpj
from app.services.captura.nfe_nacional import _consultar_distdfe, _headers_soap, _obter_nsu
from app.services.captura.utils import (
    classificar_papel_documento,
    codigo_uf_ibge,
    eh_resumo_nfe,
    eh_xml_nfe_completo,
    extrair_chave_nfe,
    modelo_da_chave_nfe,
)
from app.services.certificados.mtls import CertificadoMtlsError, cliente_mtls


def _emitente_cnpj(xml_bytes: bytes) -> str | None:
    match = re.search(rb"<emit>.*?<CNPJ>(\d{14})</CNPJ>", xml_bytes, re.DOTALL)
    if match:
        return match.group(1).decode()
    match = re.search(rb"<CNPJ>(\d{14})</CNPJ>", xml_bytes)
    return match.group(1).decode() if match else None


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--empresa-id", type=int, default=4)
    args = parser.parse_args()

    init_db()
    db = SessionLocal()
    empresa = db.get(Empresa, args.empresa_id)
    if not empresa:
        print("Empresa nao encontrada.")
        return 1
    if not empresa.certificado_thumbprint:
        print("Sem certificado.")
        return 1

    cnpj = limpar_cnpj(empresa.cnpj)
    cuf = codigo_uf_ibge(empresa.uf)
    nsu = _obter_nsu(db, empresa.id)
    nfe_bd = (
        db.query(DocumentoFiscal)
        .filter_by(empresa_id=empresa.id, tipo=TipoDocumento.NFE.value)
        .count()
    )
    prest_bd = (
        db.query(DocumentoFiscal)
        .filter_by(empresa_id=empresa.id, tipo=TipoDocumento.NFE.value, papel="prestador")
        .count()
    )
    tom_bd = (
        db.query(DocumentoFiscal)
        .filter_by(empresa_id=empresa.id, tipo=TipoDocumento.NFE.value, papel="tomador")
        .count()
    )

    print("=" * 70)
    print(f"Empresa: {empresa.razao_social} (id={empresa.id})")
    print(f"CNPJ: {empresa.cnpj} | UF: {empresa.uf} | NSU: {nsu}")
    print(f"Banco: {nfe_bd} NFe ({prest_bd} emitidas/prestador, {tom_bd} recebidas/tomador)")
    print("=" * 70)

    try:
        with cliente_mtls(empresa.certificado_thumbprint, timeout=90) as client:
            lote = _consultar_distdfe(
                client, empresa.cnpj, nsu, cuf, _headers_soap()
            )
    except CertificadoMtlsError as exc:
        print(f"ERRO: {exc}")
        return 1

    print(f"\ncStat: {lote.cstat} | {lote.motivo}")
    print(f"docZip: {len(lote.docs)} | ultNSU: {lote.ult_nsu} | maxNSU: {lote.max_nsu}")

    if lote.cstat == "656":
        print("\nBLOQUEIO 656 — tente outra empresa ou aguarde ~1h.")
        return 2

    stats = {
        "completo_emitida": 0,
        "completo_recebida": 0,
        "resumo_recebida": 0,
        "resumo_emitida": 0,
        "outros": 0,
    }
    amostra: list[str] = []

    for xml in lote.docs:
        chave = extrair_chave_nfe(xml) or "?"
        mod = modelo_da_chave_nfe(chave) or "?"
        if eh_xml_nfe_completo(xml):
            papel = classificar_papel_documento(xml, TipoDocumento.NFE.value, cnpj)
            emit = _emitente_cnpj(xml) or "?"
            if papel == "prestador":
                stats["completo_emitida"] += 1
                rotulo = "EMITIDA (XML completo)"
            else:
                stats["completo_recebida"] += 1
                rotulo = "RECEBIDA (XML completo)"
            if len(amostra) < 10:
                amostra.append(f"  {rotulo} | mod={mod} | chave={chave[:12]}… | emit={emit[:8]}…")
        elif eh_resumo_nfe(xml):
            emit = _emitente_cnpj(xml)
            if emit == cnpj:
                stats["resumo_emitida"] += 1
                rotulo = "EMITIDA (resumo resNFe)"
            else:
                stats["resumo_recebida"] += 1
                rotulo = "RECEBIDA (resumo resNFe)"
            if len(amostra) < 10:
                amostra.append(f"  {rotulo} | mod={mod} | chave={chave[:12]}…")
        else:
            stats["outros"] += 1

    print("\nClassificacao do lote:")
    for k, v in stats.items():
        if v:
            print(f"  {k}: {v}")
    if amostra:
        print("\nAmostra:")
        print("\n".join(amostra))
    elif not lote.docs:
        print("\nNenhum docZip neste lote (fila vazia no NSU atual — cStat 137).")

    print("\n" + "=" * 70)
    db.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
