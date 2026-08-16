"""Compara rotas nacional vs RS/SC e diagnostica por que XMLs não foram salvos."""
from __future__ import annotations

import sys
from collections import defaultdict
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.config import DOCUMENTOS_FISCAIS_DIR
from app.database import SessionLocal, init_db
from app.models.captura import DocumentoFiscal, NsuControle
from app.models.empresa import Empresa
from app.services.captura import nfe_nacional, nfe_sc_contador, nfce_sc_contador
from app.services.captura.dist_contador import (
    headers_soap11,
    montar_envelope_soap11,
    parse_resposta_dist,
)
from app.services.captura.nfe_nacional import _consultar_distdfe, _headers_soap
from app.services.captura.nfe_sc_contador import (
    NS_SC,
    SC_SOAP_ACTION,
    _montar_dist_nfe_sc,
)
from app.services.captura.nfce_sc_contador import (
    NFCE_SC_SOAP_ACTION,
    NS_NFCE_SC,
    _montar_dist_nfce_sc,
)
from app.services.captura.utils import (
    codigo_uf_ibge,
    eh_xml_nfe_completo,
    extrair_chave_nfe,
    extrair_data_emissao_nfe,
)
from app.services.certificados.mtls import cliente_mtls
from app.services.certificados.windows import obter_certificados_contador
from app.services.empresas.contador import listar_contadores_empresa

EMPRESA_ID = 2


def classificar_xml(xml_bytes: bytes) -> str:
    amostra = xml_bytes[:4000]
    if b"procEventoNFe" in amostra or b"resEvento" in amostra:
        return "evento"
    if b"resNFe" in amostra and b"nfeProc" not in amostra and b"procNFe" not in amostra:
        return "resumo_resNFe"
    if b"resNFCe" in amostra and b"nfeProc" not in amostra and b"procNFe" not in amostra:
        return "resumo_resNFCe"
    if eh_xml_nfe_completo(xml_bytes):
        return "xml_completo"
    return "outro"


def analisar_lote_docs(docs: list[bytes]) -> dict:
    stats: dict[str, int] = defaultdict(int)
    chaves_completas: list[str] = []
    chaves_resumo: list[str] = []
    for raw in docs:
        tipo = classificar_xml(raw)
        stats[tipo] += 1
        chave = extrair_chave_nfe(raw)
        if not chave:
            continue
        if tipo == "xml_completo":
            chaves_completas.append(chave)
        elif tipo.startswith("resumo"):
            chaves_resumo.append(chave)
    return {
        "stats": dict(stats),
        "chaves_completas": chaves_completas,
        "chaves_resumo": chaves_resumo,
    }


def probe_nacional(db, empresa, thumbprint: str) -> dict:
    cnpj = empresa.cnpj
    cuf = codigo_uf_ibge(empresa.uf)
    nsu = (
        db.query(NsuControle)
        .filter_by(empresa_id=empresa.id, tipo_documento="nfe")
        .first()
    )
    ult_nsu = (nsu.ultimo_nsu if nsu else "0").zfill(15)
    headers = _headers_soap()
    with cliente_mtls(thumbprint, timeout=90) as client:
        lote = _consultar_distdfe(client, cnpj, ult_nsu, cuf, headers, None)
    info = analisar_lote_docs(lote.docs)
    return {
        "rota": "NFe nacional (DistDFe)",
        "cstat": lote.cstat,
        "motivo": lote.motivo,
        "ult_nsu": lote.ult_nsu,
        "max_nsu": lote.max_nsu,
        "qt_docs": len(lote.docs),
        **info,
    }


def probe_sc_nfe(client, cnpj: str, ator: str, ult_nsu: str) -> dict:
    business = _montar_dist_nfe_sc(cnpj, ator, ult_nsu)
    envelope = montar_envelope_soap11(
        namespace=NS_SC,
        operacao="NfeDownloadContab",
        parametro="pXml",
        business_xml=business,
    )
    headers = headers_soap11(SC_SOAP_ACTION)
    resp = client.post(
        __import__("app.config", fromlist=["NFE_SC_DIST_URL"]).NFE_SC_DIST_URL,
        content=envelope.encode("utf-8"),
        headers=headers,
    )
    resp.raise_for_status()
    lote = parse_resposta_dist(resp.text)
    info = analisar_lote_docs(lote.docs)
    return {
        "rota": f"NFe SC ator={ator}",
        "cstat": lote.cstat,
        "motivo": lote.motivo,
        "ult_nsu": lote.ult_nsu_ret or lote.ult_nsu,
        "qt_dfe_ret": lote.qt_dfe_ret,
        "qt_docs": len(lote.docs),
        **info,
    }


def probe_sc_nfce(client, cnpj: str, ator: str, ult_nsu: str) -> dict:
    business = _montar_dist_nfce_sc(cnpj, ator, ult_nsu)
    envelope = montar_envelope_soap11(
        namespace=NS_NFCE_SC,
        operacao="nfceDownloadContab",
        business_xml=business,
        parametro=None,
    )
    headers = headers_soap11(NFCE_SC_SOAP_ACTION)
    from app.config import NFCE_SC_DIST_URL

    resp = client.post(
        NFCE_SC_DIST_URL,
        content=envelope.encode("utf-8"),
        headers=headers,
    )
    resp.raise_for_status()
    lote = parse_resposta_dist(resp.text)
    info = analisar_lote_docs(lote.docs)
    return {
        "rota": f"NFC-e SC ator={ator}",
        "cstat": lote.cstat,
        "motivo": lote.motivo,
        "ult_nsu": lote.ult_nsu_ret or lote.ult_nsu,
        "qt_dfe_ret": lote.qt_dfe_ret,
        "qt_docs": len(lote.docs),
        **info,
    }


def chaves_no_banco(db, empresa_id: int) -> set[str]:
    return {
        d.chave_acesso
        for d in db.query(DocumentoFiscal).filter_by(empresa_id=empresa_id).all()
    }


def chaves_com_xml_disco(db, empresa_id: int) -> set[str]:
    ok: set[str] = set()
    for d in db.query(DocumentoFiscal).filter_by(empresa_id=empresa_id).all():
        if d.caminho_xml and (DOCUMENTOS_FISCAIS_DIR / d.caminho_xml).is_file():
            ok.add(d.chave_acesso)
    return ok


def simular_captura(db, empresa, thumbprint_emp, thumbprint_cont) -> dict:
    chaves_db = chaves_com_xml_disco(db, empresa.id)
    stats = {"novos": 0, "pulados": 0, "rotas": {}}

    def on_doc(doc):
        stats["novos"] += 1

    def on_pulado(_comp=None):
        stats["pulados"] += 1

    if thumbprint_emp:
        r = nfe_nacional.capturar_nfe_empresa(
            db, empresa, "08/2026", thumbprint_emp, set(chaves_db),
            on_documento=on_doc, on_pulado=on_pulado,
        )
        stats["rotas"]["nacional"] = len(r)

    cont = listar_contadores_empresa(db, empresa)
    tp = cont[0].thumbprint if cont else thumbprint_cont
    if tp:
        r2 = nfe_sc_contador.capturar_nfe_sc_empresa(
            db, empresa, "08/2026", tp, set(chaves_db),
            on_documento=on_doc, on_pulado=on_pulado,
        )
        stats["rotas"]["nfe_sc"] = len(r2)
        r3 = nfce_sc_contador.capturar_nfce_sc_empresa(
            db, empresa, "08/2026", tp, set(chaves_db),
            on_documento=on_doc, on_pulado=on_pulado,
        )
        stats["rotas"]["nfce_sc"] = len(r3)
    return stats


def main() -> None:
    init_db()
    db = SessionLocal()
    empresa = db.get(Empresa, EMPRESA_ID)
    if not empresa:
        print("Empresa não encontrada")
        return

    print("=" * 60)
    print(f"Empresa: {empresa.razao_social} ({empresa.cnpj_formatado}) UF={empresa.uf}")
    print(f"Certificado: {empresa.certificado_status} | thumb={empresa.certificado_thumbprint}")
    contadores = listar_contadores_empresa(db, empresa)
    print(f"Contadores: {[c.thumbprint[:12] for c in contadores]}")
    print()

    chaves_db = chaves_no_banco(db, empresa.id)
    chaves_disco = chaves_com_xml_disco(db, empresa.id)
    print(f"Banco: {len(chaves_db)} chaves | Com XML no disco: {len(chaves_disco)}")
    sem_arquivo = chaves_db - chaves_disco
    if sem_arquivo:
        print(f"  Registros SEM arquivo no disco: {len(sem_arquivo)}")
    print()

    print("=== NSUs atuais ===")
    for nsu in db.query(NsuControle).filter_by(empresa_id=empresa.id).order_by(NsuControle.tipo_documento):
        print(f"  {nsu.tipo_documento}: {nsu.ultimo_nsu}")
    print()

    resultados: list[dict] = []

    if empresa.certificado_thumbprint:
        print("--- Sondagem NFe NACIONAL ---")
        try:
            r = probe_nacional(db, empresa, empresa.certificado_thumbprint)
            resultados.append(r)
            print(f"  cStat={r['cstat']} | docs={r['qt_docs']} | tipos={r['stats']}")
            print(f"  NSU req→ret: {r.get('ult_nsu')} | motivo: {(r.get('motivo') or '')[:80]}")
        except Exception as e:
            print(f"  ERRO: {e}")
        print()

    cont = contadores[0] if contadores else None
    if cont:
        print("--- Sondagem RS/SC (1 lote por rota, NSU salvo) ---")
        with cliente_mtls(cont.thumbprint, timeout=120) as client:
            for tipo, ator in [("nfe_sc_3", "3"), ("nfe_sc_1", "1"), ("nfce_sc_3", "3"), ("nfce_sc_1", "1")]:
                reg = db.query(NsuControle).filter_by(empresa_id=empresa.id, tipo_documento=tipo).first()
                ult = (reg.ultimo_nsu if reg else "0").zfill(15)
                try:
                    if tipo.startswith("nfce"):
                        r = probe_sc_nfce(client, empresa.cnpj, ator, ult)
                    else:
                        r = probe_sc_nfe(client, empresa.cnpj, ator, ult)
                    resultados.append(r)
                    print(f"  {r['rota']}: cStat={r['cstat']} docs={r['qt_docs']} tipos={r['stats']} qtDfeRet={r.get('qt_dfe_ret')}")
                    if r["chaves_completas"]:
                        print(f"    chaves completas: {len(r['chaves_completas'])}")
                    if r["chaves_resumo"]:
                        print(f"    chaves RESUMO (ignoradas): {len(r['chaves_resumo'])}")
                except Exception as e:
                    print(f"  {tipo}: ERRO {e}")
        print()

    print("=== Comparação: chaves da SEFAZ vs banco ===")
    todas_chaves_api: set[str] = set()
    todas_resumo: set[str] = set()
    for r in resultados:
        todas_chaves_api.update(r.get("chaves_completas", []))
        todas_resumo.update(r.get("chaves_resumo", []))

    novas_completas = todas_chaves_api - chaves_disco
    ja_existem = todas_chaves_api & chaves_disco
    resumo_nao_salvas = todas_resumo - chaves_disco

    print(f"  XML completo retornado agora: {len(todas_chaves_api)}")
    print(f"    já no disco (seriam pulados): {len(ja_existem)}")
    print(f"    seriam NOVOS: {len(novas_completas)}")
    print(f"  Resumos (resNFe/resNFCe — sistema ignora): {len(todas_resumo)}")
    if resumo_nao_salvas:
        print(f"    resumos sem XML completo no banco: {len(resumo_nao_salvas)}")
        for ch in list(resumo_nao_salvas)[:3]:
            print(f"      exemplo: {ch[:20]}…")

    if novas_completas:
        print("\n  Amostra chaves novas:")
        for ch in list(novas_completas)[:5]:
            print(f"    {ch}")

    print("\n=== Simulação captura (chaves com XML no disco) ===")
    try:
        sim = simular_captura(
            db, empresa,
            empresa.certificado_thumbprint,
            cont.thumbprint if cont else None,
        )
        print(f"  Novos salvos: {sim['novos']} | Pulados (já existentes): {sim['pulados']}")
        print(f"  Por rota: {sim['rotas']}")
    except Exception as e:
        print(f"  ERRO simulação: {e}")

    db.close()


if __name__ == "__main__":
    main()
