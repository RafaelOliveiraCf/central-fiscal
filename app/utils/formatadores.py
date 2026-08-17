import re

from app.models.empresa import formatar_cnpj, limpar_cnpj


def formatar_cpf(cpf: str) -> str:
    c = re.sub(r"\D", "", cpf or "")
    if len(c) != 11:
        return cpf
    return f"{c[:3]}.{c[3:6]}.{c[6:9]}-{c[9:]}"


def formatar_documento(documento: str | None, tipo: str) -> str:
    if not documento:
        return "—"
    if tipo == "cnpj":
        return formatar_cnpj(documento)
    if tipo == "cpf":
        return formatar_cpf(documento)
    return documento


def extrair_nome_certificado(subject: str) -> str:
    """Extrai razão social / nome do campo CN do subject ICP-Brasil."""
    if not subject:
        return "—"

    match = re.search(r"CN=([^:,]+)", subject, re.IGNORECASE)
    if not match:
        return subject[:80]

    nome = match.group(1).strip()
    # Remove CNPJ/CPF anexado ao nome (ex.: "EMPRESA LTDA:12345678000199")
    nome = re.sub(r":\d{11,14}$", "", nome).strip()
    return nome or "—"


_LABEL_TIPO_DOCUMENTO = {
    "nfse": "NFSe",
    "nfse_panambi": "NFs - Panambi",
    "nfe": "NFe",
    "nfce": "NFC-e",
    "cte": "CTe",
    "nfe_nacional": "NFe nacional",
    "nfe_rs": "NFe/NFC-e RS",
    "nfe_sc": "NFe/NFC-e SC",
}


def label_tipo_documento(tipo: str) -> str:
    chave = (tipo or "").strip().lower()
    return _LABEL_TIPO_DOCUMENTO.get(chave, (tipo or "—").upper())


def formatar_tipos_documento_csv(tipos_csv: str | None) -> str:
    if not tipos_csv:
        return "—"
    partes = [p.strip() for p in tipos_csv.split(",") if p.strip()]
    return ", ".join(label_tipo_documento(p) for p in partes)


def formatar_moeda_br(valor: float | int | None) -> str:
    if valor is None:
        return "R$ 0,00"
    texto = f"{float(valor):,.2f}"
    return "R$ " + texto.replace(",", "X").replace(".", ",").replace("X", ".")
