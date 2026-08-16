"""Teste rápido do SOAP NFe DistDFe."""
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.config import NFE_DIST_DFE_URL, NFE_TP_AMB
from app.database import SessionLocal
from app.models.empresa import Empresa
from app.services.certificados.mtls import cliente_mtls

emp = SessionLocal().query(Empresa).get(1)
cnpj = re.sub(r"\D", "", emp.cnpj)
ult = "0" * 15
body = (
    f'<distDFeInt versao="1.01" xmlns="http://www.portalfiscal.inf.br/nfe">'
    f"<tpAmb>{NFE_TP_AMB}</tpAmb><cUFAutor>33</cUFAutor><CNPJ>{cnpj}</CNPJ>"
    f"<distNSU><ultNSU>{ult}</ultNSU></distNSU></distDFeInt>"
)
envelope = (
    '<?xml version="1.0" encoding="UTF-8"?>'
    '<soap12:Envelope xmlns:soap12="http://www.w3.org/2003/05/soap-envelope">'
    "<soap12:Body>"
    '<nfeDistDFeInteresse xmlns="http://www.portalfiscal.inf.br/nfe/wsdl/NFeDistribuicaoDFe">'
    f"<nfeDadosMsg>{body}</nfeDadosMsg>"
    "</nfeDistDFeInteresse></soap12:Body></soap12:Envelope>"
)
action = (
    "http://www.portalfiscal.inf.br/nfe/wsdl/NFeDistribuicaoDFe/nfeDistDFeInteresse"
)
headers = {
    "Content-Type": f'application/soap+xml; charset=utf-8; action="{action}"',
}
with cliente_mtls(emp.certificado_thumbprint, timeout=90) as client:
    r = client.post(NFE_DIST_DFE_URL, content=envelope.encode("utf-8"), headers=headers)
    print("status", r.status_code)
    m = re.search(r"<cStat>(\d+)</cStat>", r.text)
    m2 = re.search(r"<xMotivo>([^<]+)</xMotivo>", r.text)
    print("cStat", m.group(1) if m else "?", m2.group(1) if m2 else "")
    print(r.text[:1000])
