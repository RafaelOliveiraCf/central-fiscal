"""Teste rápido do SOAP CTe DistDFe."""
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.config import CTE_DIST_DFE_URL, NFE_TP_AMB
from app.database import SessionLocal
from app.models.empresa import Empresa
from app.services.captura.utils import codigo_uf_ibge
from app.services.certificados.mtls import cliente_mtls

NS_CTE = "http://www.portalfiscal.inf.br/cte"
NS_CTE_WSDL = "http://www.portalfiscal.inf.br/cte/wsdl/CTeDistribuicaoDFe"
ACTION = f"{NS_CTE_WSDL}/cteDistDFeInteresse"

emp = SessionLocal().query(Empresa).get(1)
cnpj = re.sub(r"\D", "", emp.cnpj)
cuf = codigo_uf_ibge(emp.uf) or ""
cuf_tag = f"<cUFAutor>{cuf}</cUFAutor>" if cuf else ""
ult = "0" * 15
dist = (
    f'<distDFeInt versao="1.00" xmlns="{NS_CTE}">'
    f"<tpAmb>{NFE_TP_AMB}</tpAmb>{cuf_tag}<CNPJ>{cnpj}</CNPJ>"
    f"<distNSU><ultNSU>{ult}</ultNSU></distNSU></distDFeInt>"
)
envelope = (
    '<?xml version="1.0" encoding="UTF-8"?>'
    '<soap12:Envelope xmlns:soap12="http://www.w3.org/2003/05/soap-envelope">'
    "<soap12:Body>"
    f'<cteDistDFeInteresse xmlns="{NS_CTE_WSDL}">'
    f'<cteDadosMsg xmlns="{NS_CTE_WSDL}">{dist}</cteDadosMsg>'
    "</cteDistDFeInteresse></soap12:Body></soap12:Envelope>"
)
headers = {
    "Content-Type": f'application/soap+xml; charset=utf-8; action="{ACTION}"',
}
with cliente_mtls(emp.certificado_thumbprint, timeout=90) as client:
    r = client.post(CTE_DIST_DFE_URL, content=envelope.encode("utf-8"), headers=headers)
    print("status", r.status_code)
    m = re.search(r"<cStat>(\d+)</cStat>", r.text)
    m2 = re.search(r"<xMotivo>([^<]+)</xMotivo>", r.text)
    m3 = re.search(r"<ultNSU>(\d+)</ultNSU>", r.text)
    print("cStat", m.group(1) if m else "?", m2.group(1) if m2 else "")
    print("ultNSU", m3.group(1) if m3 else "?")
    print(r.text[:1200])
