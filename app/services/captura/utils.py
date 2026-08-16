"""Utilitários compartilhados entre rotas de captura."""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import datetime


from app.models.captura import PapelNota, TipoDocumento

NS_NFE = {"nfe": "http://www.portalfiscal.inf.br/nfe"}
NS_CTE = {"cte": "http://www.portalfiscal.inf.br/cte"}

_UF_SIGLA_PARA_IBGE: dict[str, str] = {
    "AC": "12",
    "AL": "27",
    "AM": "13",
    "AP": "16",
    "BA": "29",
    "CE": "23",
    "DF": "53",
    "ES": "32",
    "GO": "52",
    "MA": "21",
    "MG": "31",
    "MS": "50",
    "MT": "51",
    "PA": "15",
    "PB": "25",
    "PE": "26",
    "PI": "22",
    "PR": "41",
    "RJ": "33",
    "RN": "24",
    "RO": "11",
    "RR": "14",
    "RS": "43",
    "SC": "42",
    "SE": "28",
    "SP": "35",
    "TO": "17",
}


_CUF_IBGE_VALIDOS = frozenset(_UF_SIGLA_PARA_IBGE.values())

_ENCODINGS_PANAMBI: dict[str, str] = {
    "iso-8859-1": "iso-8859-1",
    "iso8859-1": "iso-8859-1",
    "latin1": "iso-8859-1",
    "latin-1": "iso-8859-1",
    "windows-1252": "cp1252",
    "utf-8": "utf-8",
    "utf8": "utf-8",
}


def decodificar_resposta_panambi(content: bytes) -> str:
    """Decodifica resposta XML do Atende.Net/Panambi (geralmente ISO-8859-1)."""
    if not content:
        return ""

    head = content[:400].decode("ascii", errors="ignore")
    match = re.search(r'encoding=["\']([^"\']+)["\']', head, flags=re.IGNORECASE)
    encoding = _ENCODINGS_PANAMBI.get(
        (match.group(1) if match else "iso-8859-1").strip().lower(),
        "iso-8859-1",
    )
    try:
        return content.decode(encoding)
    except (LookupError, UnicodeDecodeError):
        return content.decode("iso-8859-1", errors="replace")


def normalizar_texto_nfse(texto: str) -> str:
    """Corrige acentuação corrompida em textos de NFSe (capturas antigas ou mojibake)."""
    if not texto:
        return ""

    if any(marca in texto for marca in ("Ã", "Â", "ï¿½")):
        try:
            texto = texto.encode("latin-1").decode("utf-8")
        except (UnicodeDecodeError, UnicodeEncodeError):
            pass

    if "\ufffd" in texto:
        texto = re.sub(r"Manuten\ufffd{2}o", "Manutenção", texto, flags=re.IGNORECASE)
        texto = re.sub(r"CANGU\ufffdU", "CANGUÇU", texto, flags=re.IGNORECASE)
        texto = texto.replace("\ufffd", "")

    return texto


def xml_panambi_para_utf8_bytes(texto: str) -> bytes:
    """Normaliza XML Panambi decodificado para UTF-8 com declaração correta."""
    texto = texto.strip()
    if not texto:
        return b""
    texto = re.sub(
        r'(<\?xml[^?]*encoding=)["\'][^"\']+["\']',
        r'\1"UTF-8"',
        texto,
        count=1,
        flags=re.IGNORECASE,
    )
    if not texto.startswith("<?xml"):
        texto = '<?xml version="1.0" encoding="UTF-8"?>\n' + texto
    return texto.encode("utf-8")


def parse_xml_panambi(xml_bytes: bytes) -> ET.Element | None:
    """Faz parse de XML Panambi (ISO-8859-1 na origem ou UTF-8 já normalizado)."""
    texto: str | None = None
    try:
        candidato = xml_bytes.decode("utf-8")
        if "<?xml" in candidato[:200].lower():
            texto = candidato
    except UnicodeDecodeError:
        pass
    if texto is None:
        texto = decodificar_resposta_panambi(xml_bytes)
    try:
        return ET.fromstring(xml_panambi_para_utf8_bytes(texto))
    except ET.ParseError:
        return None


def codigo_uf_ibge(uf: str | None) -> str | None:
    """
    Converte sigla UF (RJ) ou código numérico para cUF IBGE (TCodUfIBGE).

    Retorna None se a UF for desconhecida ou código inválido (ex.: 91/92 Ambiente Nacional).
    O campo cUFAutor no DistDFe é opcional — omitir é preferível a enviar código inválido.
    """
    valor = (uf or "").strip().upper()
    if valor.isdigit() and len(valor) == 2:
        codigo = valor
    else:
        codigo = _UF_SIGLA_PARA_IBGE.get(valor)
    if not codigo or codigo not in _CUF_IBGE_VALIDOS:
        return None
    return codigo


@dataclass
class DocumentoBaixado:
    tipo: str
    chave_acesso: str
    xml_bytes: bytes
    data_emissao: datetime | None = None
    numero: str | None = None
    nsu: str | None = None
    pdf_bytes: bytes | None = None


def competencia_para_intervalo(competencia: str) -> tuple[datetime, datetime]:
    """Converte MM/AAAA para intervalo do mês."""
    mes, ano = competencia.split("/")
    inicio = datetime(int(ano), int(mes), 1)
    if int(mes) == 12:
        fim = datetime(int(ano) + 1, 1, 1)
    else:
        fim = datetime(int(ano), int(mes) + 1, 1)
    return inicio, fim


def _normalizar_data(data: datetime) -> datetime:
    if data.tzinfo is not None:
        return data.replace(tzinfo=None)
    return data


def extrair_competencia_nfse(xml_bytes: bytes) -> str | None:
    """Extrai competência fiscal (MM/AAAA) do campo dCompet da NFSe."""
    match = re.search(rb"<dCompet>(\d{4})-(\d{2})", xml_bytes)
    if match:
        ano = match.group(1).decode()
        mes = match.group(2).decode()
        return f"{mes}/{ano}"
    try:
        root = ET.fromstring(xml_bytes)
        found = root.find(".//{*}dCompet")
        if found is not None and found.text:
            data = _parse_data_xml(found.text)
            if data:
                return competencia_de_data(data)
    except ET.ParseError:
        pass
    return None


def competencia_da_chave_nfe(chave: str | None) -> str | None:
    """MM/AAAA a partir da chave NF-e/NFC-e (posições 2-5 = AAMM)."""
    chave = (chave or "").strip()
    if len(chave) < 6 or not chave[:6].isdigit():
        return None
    ano = int(chave[2:4])
    mes = int(chave[4:6])
    if not 1 <= mes <= 12:
        return None
    return f"{mes:02d}/20{ano:02d}"


def modelo_da_chave_nfe(chave: str | None) -> str | None:
    """Modelo fiscal na chave: 55 (NF-e) ou 65 (NFC-e)."""
    chave = (chave or "").strip()
    if len(chave) < 22:
        return None
    mod = chave[20:22]
    return mod if mod in ("55", "65") else None


def tipo_fiscal_por_chave(chave: str | None, tipo: str) -> str:
    """Separa NF-e (55) e NFC-e (65) para pasta/BD."""
    mod = modelo_da_chave_nfe(chave)
    if mod == "65":
        return TipoDocumento.NFCE.value
    if mod == "55":
        return TipoDocumento.NFE.value
    if tipo == TipoDocumento.NFCE.value:
        return TipoDocumento.NFE.value
    return tipo or TipoDocumento.NFE.value


def competencia_do_documento(
    tipo: str,
    xml_bytes: bytes,
    data_emissao: datetime | None,
    chave_acesso: str | None = None,
) -> str | None:
    """Competência fiscal para pasta/BD — NFSe usa dCompet; demais usam emissão."""
    if tipo == TipoDocumento.NFSE.value:
        return extrair_competencia_nfse(xml_bytes) or competencia_de_data(data_emissao)
    comp = competencia_de_data(data_emissao)
    if comp:
        return comp
    chave = chave_acesso or extrair_chave_nfe(xml_bytes)
    return competencia_da_chave_nfe(chave)


def documento_competencia_igual(competencia_doc: str | None, competencia: str) -> bool:
    if not competencia_doc:
        return False
    return competencia_doc == competencia


def documento_na_competencia(data: datetime | None, competencia: str) -> bool:
    if data is None:
        return False
    data = _normalizar_data(data)
    inicio, fim = competencia_para_intervalo(competencia)
    return inicio <= data < fim


def competencia_de_data(data: datetime | None) -> str | None:
    """Converte data de emissão para MM/AAAA."""
    if data is None:
        return None
    data = _normalizar_data(data)
    return f"{data.month:02d}/{data.year}"


def _parse_data_xml(valor: str) -> datetime | None:
    texto = (valor or "").strip()
    if not texto:
        return None
    if "T" in texto:
        texto = texto.replace("Z", "+00:00")
        try:
            return datetime.fromisoformat(texto[:25])
        except ValueError:
            pass
    for fmt, size in (("%Y-%m-%dT%H:%M:%S", 19), ("%Y-%m-%d", 10)):
        try:
            return datetime.strptime(texto[:size], fmt)
        except ValueError:
            continue
    return None


def extrair_data_emissao_nfse(xml_bytes: bytes) -> datetime | None:
    caminhos = (
        ".//{*}dhEmi",
        ".//{*}dtEmi",
        ".//{*}dEmi",
        ".//{*}DataEmissao",
        ".//{*}DataHoraGeracao",
        ".//{*}data_nfse",
        ".//{*}data_fato",
    )
    try:
        root = ET.fromstring(xml_bytes)
        for path in caminhos:
            found = root.find(path)
            if found is not None and found.text:
                data = _parse_data_xml(found.text)
                if data:
                    return data
                data_br = _parse_data_br(found.text)
                if data_br:
                    return data_br
    except ET.ParseError:
        pass
    for tag in (b"dhEmi", b"dtEmi", b"dEmi", b"DataEmissao", b"data_nfse", b"data_fato"):
        match = re.search(tag + rb">([^<]+)<", xml_bytes)
        if match:
            texto = match.group(1).decode()
            data = _parse_data_xml(texto)
            if data:
                return data
            data_br = _parse_data_br(texto)
            if data_br:
                return data_br
    return None


def extrair_data_emissao_cte(xml_bytes: bytes) -> datetime | None:
    match = re.search(rb"<dhEmi>([^<]+)</dhEmi>", xml_bytes)
    if not match:
        match = re.search(rb"<dEmi>([^<]+)</dEmi>", xml_bytes)
    if match:
        return _parse_data_xml(match.group(1).decode())
    return None


def extrair_chave_nfe(xml_bytes: bytes) -> str | None:
    match = re.search(rb'Id="NFe(\d{44})"', xml_bytes)
    if match:
        return match.group(1).decode()
    try:
        root = ET.fromstring(xml_bytes)
    except ET.ParseError:
        return None
    for elem in root.iter():
        tag = elem.tag.split("}")[-1] if "}" in elem.tag else elem.tag
        if tag == "chNFe" and elem.text:
            return elem.text.strip()
    match = re.search(rb"<chNFe>(\d{44})</chNFe>", xml_bytes)
    return match.group(1).decode() if match else None


def extrair_numero_nfe(xml_bytes: bytes) -> str | None:
    match = re.search(rb"<(?:\w+:)?nNF>(\d+)</(?:\w+:)?nNF>", xml_bytes)
    if match:
        return match.group(1).decode()
    try:
        root = ET.fromstring(xml_bytes)
    except ET.ParseError:
        return None
    for elem in root.iter():
        tag = elem.tag.split("}")[-1] if "}" in elem.tag else elem.tag
        if tag == "nNF" and elem.text:
            return elem.text.strip()
    return None


def eh_resumo_nfe(xml_bytes: bytes) -> bool:
    """Detecta resumo resNFe (destinatário sem manifestação)."""
    amostra = xml_bytes[:4000]
    return (
        b"resNFe" in amostra
        and b"nfeProc" not in amostra
        and b"procNFe" not in amostra
        and b"procEventoNFe" not in amostra
    )


def extrair_chave_res_nfe(xml_bytes: bytes) -> str | None:
    """Extrai chNFe de um resumo resNFe."""
    if not eh_resumo_nfe(xml_bytes):
        return None
    chave = extrair_chave_nfe(xml_bytes)
    if chave and len(chave) == 44:
        return chave
    match = re.search(rb"<chNFe>(\d{44})</chNFe>", xml_bytes)
    return match.group(1).decode() if match else None


def eh_xml_nfe_completo(xml_bytes: bytes) -> bool:
    """Ignora resumos (resNFe) e eventos — salva apenas NF-e com XML completo."""
    amostra = xml_bytes[:4000]
    if b"procEventoNFe" in amostra or b"resEvento" in amostra:
        return False
    if eh_resumo_nfe(xml_bytes):
        return False
    return bool(
        b"nfeProc" in amostra
        or b"procNFe" in amostra
        or re.search(rb"<NFe\b", amostra)
    )


def extrair_data_emissao_nfe(xml_bytes: bytes) -> datetime | None:
    for tag in ("dhEmi", "dEmi"):
        match = re.search(
            rf"<(?:\w+:)?{tag}>([^<]+)</(?:\w+:)?{tag}>".encode(),
            xml_bytes,
        )
        if match:
            data = _parse_data_xml(match.group(1).decode().strip())
            if data:
                return data
    try:
        root = ET.fromstring(xml_bytes)
    except ET.ParseError:
        return None
    for elem in root.iter():
        local = elem.tag.split("}")[-1] if "}" in elem.tag else elem.tag
        if local in ("dhEmi", "dEmi") and elem.text:
            data = _parse_data_xml(elem.text.strip())
            if data:
                return data
    return None


def extrair_chave_cte(xml_bytes: bytes) -> str | None:
    match = re.search(rb"<chCTe>(\d{44})</chCTe>", xml_bytes)
    if match:
        return match.group(1).decode()
    match = re.search(rb'Id="CTe(\d{44})"', xml_bytes)
    if match:
        return match.group(1).decode()
    try:
        root = ET.fromstring(xml_bytes)
    except ET.ParseError:
        return None
    for elem in root.iter():
        tag = elem.tag.split("}")[-1] if "}" in elem.tag else elem.tag
        if tag == "chCTe" and elem.text:
            return elem.text.strip()
    return None


def extrair_numero_cte(xml_bytes: bytes) -> str | None:
    match = re.search(rb"<nCT>(\d+)</nCT>", xml_bytes)
    return match.group(1).decode() if match else None


def eh_xml_cte_completo(xml_bytes: bytes) -> bool:
    """Ignora eventos e resumos — salva apenas CT-e com XML completo."""
    amostra = xml_bytes[:4000]
    if b"procEventoCTe" in amostra or b"resEvento" in amostra:
        return False
    if b"resCTe" in amostra and b"cteProc" not in amostra and b"procCTe" not in amostra:
        return False
    return bool(
        b"cteProc" in amostra
        or b"procCTe" in amostra
        or re.search(rb"<CTe\b", amostra)
    )


def _texto_tag_xml(xml_bytes: bytes, *nomes: str) -> str | None:
    try:
        root = ET.fromstring(xml_bytes)
    except ET.ParseError:
        return None
    nomes_set = {n.lower() for n in nomes}
    for elem in root.iter():
        tag = elem.tag.split("}")[-1].lower()
        if tag in nomes_set and elem.text and elem.text.strip():
            return elem.text.strip()
    return None


def _parse_data_br(valor: str) -> datetime | None:
    match = re.match(r"(\d{2})/(\d{2})/(\d{4})", (valor or "").strip())
    if not match:
        return None
    dia, mes, ano = match.groups()
    try:
        return datetime(int(ano), int(mes), int(dia))
    except ValueError:
        return None


def eh_xml_nfse_panambi(xml_bytes: bytes) -> bool:
    amostra = xml_bytes[:8000]
    return b"<numero_nfse>" in amostra or b"<cod_verificador_autenticidade>" in amostra


def extrair_numero_nfse(xml_bytes: bytes) -> str | None:
    numero = _texto_tag_xml(xml_bytes, "numero_nfse", "nNFSe", "Numero")
    return numero or None


def extrair_chave_nfse(xml_bytes: bytes) -> str | None:
    match = re.search(rb"<chNFSe>(\d{50})</chNFSe>", xml_bytes)
    if match:
        return match.group(1).decode()
    match = re.search(rb"<chaveAcesso>([^<]+)</chaveAcesso>", xml_bytes)
    if match:
        return match.group(1).decode().strip()

    if eh_xml_nfse_panambi(xml_bytes):
        codigo = _texto_tag_xml(xml_bytes, "cod_verificador_autenticidade")
        numero = _texto_tag_xml(xml_bytes, "numero_nfse")
        if codigo and numero:
            return f"PANAMBI{numero.zfill(9)}{re.sub(r'\\D', '', codigo)}"[:60]

    return None


def _localizar_cnpj(xml_bytes: bytes, caminhos: tuple[str, ...]) -> str | None:
    try:
        root = ET.fromstring(xml_bytes)
    except ET.ParseError:
        return None
    for path in caminhos:
        found = root.find(path)
        if found is not None and found.text:
            cnpj = re.sub(r"\D", "", found.text)
            if len(cnpj) == 14:
                return cnpj
    return None


def classificar_papel_documento(
    xml_bytes: bytes,
    tipo: str,
    cnpj_empresa: str,
) -> str:
    """
    Classifica se a nota é de prestador (emitida pela empresa) ou tomador (recebida).

    Mesma lógica do NFSE_dist: prestador = empresa no papel de emitente/prestador.
    """
    cnpj = re.sub(r"\D", "", cnpj_empresa or "")
    if not cnpj:
        return PapelNota.TOMADOR.value

    if tipo == TipoDocumento.NFSE.value:
        prestador = _localizar_cnpj(
            xml_bytes,
            (
                ".//{*}prestador/{*}CNPJ",
                ".//{*}prestador/{*}cpfcnpj",
                ".//{*}emit/{*}CNPJ",
                ".//{*}CNPJPrestador",
                ".//{*}IdentificacaoPrestador/{*}CNPJ",
                ".//{*}Prestador/{*}CpfCnpj/{*}Cnpj",
            ),
        )
        if prestador == cnpj:
            return PapelNota.PRESTADOR.value
        return PapelNota.TOMADOR.value

    if tipo in (TipoDocumento.NFE.value, TipoDocumento.NFCE.value):
        emitente = _localizar_cnpj(
            xml_bytes,
            (
                ".//{*}emit/{*}CNPJ",
                ".//{*}emit/{*}CPF",
            ),
        )
        if emitente == cnpj:
            return PapelNota.PRESTADOR.value
        return PapelNota.TOMADOR.value

    if tipo == TipoDocumento.CTE.value:
        emitente = _localizar_cnpj(xml_bytes, (".//{*}emit/{*}CNPJ",))
        if emitente == cnpj:
            return PapelNota.PRESTADOR.value
        return PapelNota.TOMADOR.value

    return PapelNota.TOMADOR.value


def proximo_nsu(nsu_atual: str) -> str:
    valor = int(nsu_atual or "0")
    return str(valor + 1).zfill(15)
