"""Leitura da carteira Panambi (Relatorio.xlsx) e vínculo com empresas."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from io import BytesIO

from openpyxl import load_workbook
from sqlalchemy.orm import Session

from app.models.empresa import Empresa, limpar_cnpj
from app.services.auth.scope import empresas_query

_SUFFIXES = frozenset({"LTDA", "ME", "EIRELI", "EPP", "SA", "S/A", "SS", "CIA", "COMPANHIA"})
_COLUNAS_CNPJ = ("cnpj", "cnpj/cpf", "cnpj cpf", "documento", "cgc")
_COLUNAS_CADASTRO = (
    "cadastro",
    "cadastro economico",
    "cadastroeconomico",
    "cadastro_economico",
    "codigo economico",
)
_COLUNAS_SERIE = ("serie", "serie nfse", "serie_nfse")
_COLUNAS_RAZAO = (
    "razao social",
    "razaosocial",
    "nome",
    "contribuinte",
    "contribuinte - nome razao",
    "contribuinte - nome razão",
)
_MASCARA_CNPJ_RE = re.compile(
    r"\*+\.\*+\.\*(?P<raiz>\d+)/(?P<filial>\d+)\*+",
    re.IGNORECASE,
)


@dataclass
class LinhaPanambi:
    linha: int
    cadastro_economico: str
    razao_social: str
    cnpj: str | None = None
    cnpj_mascarado: str | None = None
    serie: str = "1"
    situacao: str = "Ativo"
    contribuinte_codigo: str | None = None


@dataclass
class ResultadoLinhaPanambi:
    linha: int
    cadastro_economico: str
    razao_social: str
    cnpj: str | None
    status: str
    mensagem: str
    empresa_id: int | None = None


@dataclass
class ResultadoPanambi:
    total_linhas: int = 0
    vinculados: int = 0
    atualizados: int = 0
    sem_vinculo: int = 0
    ambiguos: int = 0
    inativos_ignorados: int = 0
    linhas: list[ResultadoLinhaPanambi] = field(default_factory=list)


def _celula_str(valor) -> str:
    if valor is None:
        return ""
    if isinstance(valor, float) and valor.is_integer():
        return str(int(valor))
    return str(valor).strip()


def _normalizar_cabecalho(valor) -> str:
    if valor is None:
        return ""
    texto = unicodedata.normalize("NFKD", str(valor))
    texto = "".join(c for c in texto if not unicodedata.combining(c))
    texto = re.sub(r"\s+", " ", texto.strip().lower())
    return texto


def _parece_codigo_economico(valor: str) -> bool:
    digitos = re.sub(r"\D", "", valor or "")
    return len(digitos) >= 3 and digitos.isdigit()


def _normalizar_situacao(valor: str | None) -> str:
    texto = unicodedata.normalize("NFKD", valor or "Ativo")
    texto = "".join(c for c in texto if not unicodedata.combining(c))
    texto = texto.strip().upper()
    if texto in ("ATIVO", "A"):
        return "ATIVO"
    return texto


def normalizar_razao_social(valor: str | None) -> str:
    if not valor or not str(valor).strip():
        return ""
    texto = unicodedata.normalize("NFKD", str(valor))
    texto = "".join(c for c in texto if not unicodedata.combining(c))
    texto = texto.upper()
    texto = texto.replace("&", " E ")
    texto = re.sub(r"[^A-Z0-9\s]", " ", texto)
    texto = re.sub(r"\s+", " ", texto).strip()
    tokens = [t for t in texto.split() if t not in _SUFFIXES]
    return " ".join(tokens)


def _similaridade_nome(a: str, b: str) -> float:
    if not a or not b:
        return 0.0
    return SequenceMatcher(None, a, b).ratio()


def extrair_fragmentos_cnpj_mascarado(valor: str | None) -> tuple[str, str] | None:
    """
    Extrai fragmentos visíveis do CNPJ mascarado da prefeitura.

    Ex.: ``**.***.*94/00**-**`` → (``94``, ``00``)
    """
    if not valor:
        return None
    texto = str(valor).strip()
    match = _MASCARA_CNPJ_RE.search(texto)
    if match:
        return match.group("raiz"), match.group("filial")
    digitos = re.findall(r"\d+", texto)
    if len(digitos) >= 2:
        return digitos[0], digitos[1]
    return None


def cnpj_compativel_mascarado(cnpj: str, mascara: str | None) -> bool:
    """Verifica se o CNPJ completo é compatível com o CNPJ parcialmente mascarado."""
    if not mascara or "*" not in mascara:
        cnpj_limpo = limpar_cnpj(mascara or "")
        if len(cnpj_limpo) == 14:
            return cnpj_limpo == limpar_cnpj(cnpj)
        return True

    fragmentos = extrair_fragmentos_cnpj_mascarado(mascara)
    if not fragmentos:
        return True

    cnpj_limpo = limpar_cnpj(cnpj)
    if len(cnpj_limpo) != 14:
        return False

    raiz_visivel, filial_visivel = fragmentos
    raiz8 = cnpj_limpo[:8]
    filial4 = cnpj_limpo[8:12]

    raiz_ok = raiz8.endswith(raiz_visivel) or raiz_visivel in raiz8
    filial_ok = filial4.startswith(filial_visivel) or filial_visivel in filial4
    return raiz_ok and filial_ok


def _planilha_e_relatorio_prefeitura(linhas: list[tuple]) -> bool:
    for row in linhas[:30]:
        if not row:
            continue
        texto_linha = " ".join(_normalizar_cabecalho(c) for c in row if c)
        if "consultar economico" in texto_linha:
            return True
        if any(_normalizar_cabecalho(c) == "cadastro" for c in row if c):
            return True
    return False


def detectar_formato_planilha(conteudo: bytes) -> str:
    """
    Retorna: 'cnpj' | 'panambi' | 'misto'.
    """
    wb = load_workbook(BytesIO(conteudo), read_only=True, data_only=True)
    ws = wb.active
    if ws is None:
        wb.close()
        raise ValueError("Planilha Excel vazia.")

    linhas = list(ws.iter_rows(values_only=True, max_row=30))
    wb.close()
    if not linhas:
        raise ValueError("Planilha Excel sem dados.")

    if _planilha_e_relatorio_prefeitura(linhas):
        return "panambi"

    primeira = linhas[0]
    a0 = _normalizar_cabecalho(primeira[0] if primeira else "")
    if a0 in ("cadastro", "cadastroeconomico"):
        return "panambi"

    headers = [_normalizar_cabecalho(c) for c in primeira]
    tem_cnpj = any(h in _COLUNAS_CNPJ or "cnpj" in h for h in headers)
    tem_cadastro = any(h in _COLUNAS_CADASTRO or h.startswith("cadastro") for h in headers)
    if tem_cadastro and tem_cnpj:
        return "misto"
    if tem_cadastro:
        return "panambi"

    return "cnpj"


def _encontrar_linha_cabecalho(linhas: list[tuple]) -> int | None:
    for idx, row in enumerate(linhas):
        if not row:
            continue
        for cell in row:
            if _normalizar_cabecalho(cell) == "cadastro":
                return idx
    return None


def _indice_coluna(headers: list[str], aliases: tuple[str, ...], *, contem: str | None = None) -> int | None:
    for idx, nome in enumerate(headers):
        if nome in aliases:
            return idx
        if contem and contem in nome:
            return idx
    return None


def _valor_coluna(row: tuple, idx: int | None) -> str:
    if idx is None or idx >= len(row):
        return ""
    return _celula_str(row[idx])


def _mapear_colunas_prefeitura(headers: list[str]) -> dict[str, int | None]:
    return {
        "cadastro": _indice_coluna(headers, _COLUNAS_CADASTRO, contem="cadastro") or 0,
        "contribuinte": _indice_coluna(
            headers,
            ("contribuinte - codigo", "contribuinte codigo", "contribuintecodigo"),
            contem="contribuinte",
        ),
        "razao": _indice_coluna(headers, _COLUNAS_RAZAO, contem="nome"),
        "cnpj": _indice_coluna(
            headers,
            _COLUNAS_CNPJ,
            contem="cpf/cnpj",
        )
        or _indice_coluna(headers, _COLUNAS_CNPJ, contem="cnpj"),
        "situacao": _indice_coluna(headers, ("situacao", "situação", "status")),
        "serie": _indice_coluna(headers, _COLUNAS_SERIE, contem="serie"),
    }


def ler_planilha_panambi(conteudo: bytes) -> list[LinhaPanambi]:
    """Lê Relatorio.xlsx (prefeitura) ou layout Central com cabeçalho nomeado."""
    wb = load_workbook(BytesIO(conteudo), read_only=True, data_only=True)
    ws = wb.active
    if ws is None:
        wb.close()
        raise ValueError("Planilha Excel vazia.")

    linhas = list(ws.iter_rows(values_only=True))
    wb.close()
    if not linhas:
        raise ValueError("Planilha Excel sem dados.")

    idx_cabecalho = _encontrar_linha_cabecalho(linhas)
    if idx_cabecalho is not None:
        return _ler_relatorio_prefeitura(linhas, idx_cabecalho)

    headers = [_normalizar_cabecalho(c) for c in linhas[0]]
    a0 = headers[0] if headers else ""
    if a0 in ("cadastro", "cadastroeconomico") or any(
        h in _COLUNAS_CADASTRO or h.startswith("cadastro") for h in headers
    ):
        return _ler_com_cabecalho(linhas)

    return _ler_layout_prefeitura_legacy(linhas)


def _ler_relatorio_prefeitura(linhas: list[tuple], idx_cabecalho: int) -> list[LinhaPanambi]:
    """Relatorio.xlsx exportado pelo portal (Consultar Econômico)."""
    headers = [_normalizar_cabecalho(c) for c in linhas[idx_cabecalho]]
    cols = _mapear_colunas_prefeitura(headers)
    resultado: list[LinhaPanambi] = []

    for offset, row in enumerate(linhas[idx_cabecalho + 1 :], start=idx_cabecalho + 2):
        cadastro = re.sub(r"\D", "", _valor_coluna(row, cols["cadastro"]))
        if not _parece_codigo_economico(cadastro):
            continue

        razao = _valor_coluna(row, cols["razao"]).strip()
        if not razao:
            continue

        cnpj_bruto = _valor_coluna(row, cols["cnpj"])
        cnpj_limpo = limpar_cnpj(cnpj_bruto)
        cnpj = cnpj_limpo if len(cnpj_limpo) == 14 else None
        cnpj_mascarado = cnpj_bruto if cnpj_bruto and "*" in cnpj_bruto else None

        situacao = _valor_coluna(row, cols["situacao"]) or "Ativo"
        contribuinte = _valor_coluna(row, cols["contribuinte"]) or None
        serie = _valor_coluna(row, cols["serie"]) or "1"

        resultado.append(
            LinhaPanambi(
                linha=offset,
                cadastro_economico=cadastro,
                razao_social=razao,
                cnpj=cnpj,
                cnpj_mascarado=cnpj_mascarado,
                serie=serie or "1",
                situacao=situacao,
                contribuinte_codigo=contribuinte,
            )
        )

    return resultado


def _ler_layout_prefeitura_legacy(linhas: list[tuple]) -> list[LinhaPanambi]:
    """Fallback para layouts antigos sem linha de cabeçalho explícita."""
    resultado: list[LinhaPanambi] = []
    inicio = 0
    a0 = _celula_str(linhas[0][0] if linhas[0] else "")
    if a0.lower() in ("cadastro", "cadastroeconomico"):
        inicio = 1

    for i, row in enumerate(linhas[inicio:], start=inicio + 1):
        cadastro = _valor_coluna(row, 0)
        if not _parece_codigo_economico(cadastro):
            continue
        razao = _valor_coluna(row, 2)
        if not razao:
            continue
        cnpj_bruto = _valor_coluna(row, 5) or _valor_coluna(row, 3)
        cnpj_limpo = limpar_cnpj(cnpj_bruto)
        cnpj = cnpj_limpo if len(cnpj_limpo) == 14 else None
        cnpj_mascarado = cnpj_bruto if cnpj_bruto and "*" in cnpj_bruto else None
        situacao = _valor_coluna(row, 7) or "Ativo"
        contribuinte = _valor_coluna(row, 1) or None
        resultado.append(
            LinhaPanambi(
                linha=i,
                cadastro_economico=re.sub(r"\D", "", cadastro),
                razao_social=razao,
                cnpj=cnpj,
                cnpj_mascarado=cnpj_mascarado,
                serie="1",
                situacao=situacao,
                contribuinte_codigo=contribuinte,
            )
        )
    return resultado


def _ler_com_cabecalho(linhas: list[tuple]) -> list[LinhaPanambi]:
    headers = [_normalizar_cabecalho(c) for c in linhas[0]]
    cols = _mapear_colunas_prefeitura(headers)
    resultado: list[LinhaPanambi] = []

    for i, row in enumerate(linhas[1:], start=2):
        cadastro = re.sub(r"\D", "", _valor_coluna(row, cols["cadastro"]))
        if not _parece_codigo_economico(cadastro):
            continue
        razao = _valor_coluna(row, cols["razao"])
        if not razao:
            continue
        cnpj_bruto = _valor_coluna(row, cols["cnpj"])
        cnpj_limpo = limpar_cnpj(cnpj_bruto)
        cnpj = cnpj_limpo if len(cnpj_limpo) == 14 else None
        cnpj_mascarado = cnpj_bruto if cnpj_bruto and "*" in cnpj_bruto else None
        serie = _valor_coluna(row, cols["serie"]) or "1"
        situacao = _valor_coluna(row, cols["situacao"]) or "Ativo"
        resultado.append(
            LinhaPanambi(
                linha=i,
                cadastro_economico=cadastro,
                razao_social=razao,
                cnpj=cnpj,
                cnpj_mascarado=cnpj_mascarado,
                serie=serie or "1",
                situacao=situacao,
            )
        )
    return resultado


def ler_linhas_mistas(conteudo: bytes) -> list[LinhaPanambi]:
    """Planilha com colunas CNPJ + CadastroEconomico (+ Série opcional)."""
    wb = load_workbook(BytesIO(conteudo), read_only=True, data_only=True)
    ws = wb.active
    if ws is None:
        wb.close()
        raise ValueError("Planilha Excel vazia.")
    linhas = list(ws.iter_rows(values_only=True))
    wb.close()
    if not linhas:
        raise ValueError("Planilha Excel sem dados.")

    headers = [_normalizar_cabecalho(c) for c in linhas[0]]
    idx_cnpj = _indice_coluna(headers, _COLUNAS_CNPJ, contem="cnpj")
    if idx_cnpj is None:
        raise ValueError("Coluna CNPJ não encontrada na planilha mista.")
    idx_cadastro = _indice_coluna(headers, _COLUNAS_CADASTRO, contem="cadastro")
    idx_serie = _indice_coluna(headers, _COLUNAS_SERIE, contem="serie")
    idx_razao = _indice_coluna(headers, _COLUNAS_RAZAO)

    resultado: list[LinhaPanambi] = []
    for i, row in enumerate(linhas[1:], start=2):
        cnpj_limpo = limpar_cnpj(_valor_coluna(row, idx_cnpj))
        if len(cnpj_limpo) != 14:
            continue
        cadastro = re.sub(r"\D", "", _valor_coluna(row, idx_cadastro)) if idx_cadastro is not None else ""
        if cadastro and not _parece_codigo_economico(cadastro):
            cadastro = ""
        razao = _valor_coluna(row, idx_razao) if idx_razao is not None else ""
        serie = _valor_coluna(row, idx_serie) or "1"
        resultado.append(
            LinhaPanambi(
                linha=i,
                cadastro_economico=cadastro,
                razao_social=razao,
                cnpj=cnpj_limpo,
                serie=serie or "1",
            )
        )
    if not resultado:
        raise ValueError("Nenhuma linha válida com CNPJ encontrada na planilha.")
    return resultado


def aplicar_cadastro_em_empresa(empresa: Empresa, linha: LinhaPanambi) -> bool:
    """Aplica cadastro/serie na empresa. Retorna True se alterou algo."""
    alterou = False
    if linha.cadastro_economico and empresa.cadastro_economico != linha.cadastro_economico:
        empresa.cadastro_economico = linha.cadastro_economico
        alterou = True
    if linha.serie and empresa.nfse_serie != linha.serie:
        empresa.nfse_serie = linha.serie
        alterou = True
    return alterou


def _candidatos_por_nome(db: Session, razao_social: str) -> list[Empresa]:
    norm_planilha = normalizar_razao_social(razao_social)
    if not norm_planilha:
        return []

    exatos: list[Empresa] = []
    aproximados: list[tuple[float, Empresa]] = []

    for empresa in empresas_query(db).all():
        norm_empresa = normalizar_razao_social(empresa.razao_social)
        if norm_empresa == norm_planilha:
            exatos.append(empresa)
            continue
        score = _similaridade_nome(norm_planilha, norm_empresa)
        if score >= 0.92:
            aproximados.append((score, empresa))

    if exatos:
        return exatos

    aproximados.sort(key=lambda item: item[0], reverse=True)
    return [empresa for _, empresa in aproximados]


def _filtrar_por_cnpj_mascarado(
    candidatos: list[Empresa],
    linha: LinhaPanambi,
) -> list[Empresa]:
    if not linha.cnpj_mascarado and not linha.cnpj:
        return candidatos

    compativeis = [
        empresa
        for empresa in candidatos
        if cnpj_compativel_mascarado(
            empresa.cnpj,
            linha.cnpj_mascarado or linha.cnpj or "",
        )
    ]
    return compativeis or candidatos


def _buscar_empresa_por_linha(db: Session, linha: LinhaPanambi) -> tuple[Empresa | None, str]:
    if linha.cnpj:
        empresa = empresas_query(db).filter_by(cnpj=linha.cnpj).first()
        if empresa:
            return empresa, "cnpj"

    candidatos = _candidatos_por_nome(db, linha.razao_social)
    if not candidatos:
        return None, "nao_encontrado"

    if linha.cnpj_mascarado:
        filtrados = _filtrar_por_cnpj_mascarado(candidatos, linha)
        if len(filtrados) == 1:
            modo = "nome+cnpj" if len(candidatos) > 1 else "nome"
            return filtrados[0], modo
        if len(filtrados) > 1:
            return None, "ambiguo"
        if len(candidatos) == 1:
            empresa = candidatos[0]
            if cnpj_compativel_mascarado(empresa.cnpj, linha.cnpj_mascarado):
                return empresa, "nome+cnpj"
            return None, "cnpj_incompativel"

    if len(candidatos) == 1:
        return candidatos[0], "nome"
    return None, "ambiguo"


def vincular_carteira_panambi(db: Session, linhas: list[LinhaPanambi]) -> ResultadoPanambi:
    resultado = ResultadoPanambi(total_linhas=len(linhas))

    for linha in linhas:
        if _normalizar_situacao(linha.situacao) != "ATIVO":
            resultado.inativos_ignorados += 1
            resultado.linhas.append(
                ResultadoLinhaPanambi(
                    linha=linha.linha,
                    cadastro_economico=linha.cadastro_economico,
                    razao_social=linha.razao_social,
                    cnpj=linha.cnpj,
                    status="Ignorado",
                    mensagem=f"Situação: {linha.situacao}",
                )
            )
            continue

        if not linha.cadastro_economico:
            resultado.sem_vinculo += 1
            resultado.linhas.append(
                ResultadoLinhaPanambi(
                    linha=linha.linha,
                    cadastro_economico="",
                    razao_social=linha.razao_social,
                    cnpj=linha.cnpj,
                    status="Sem cadastro",
                    mensagem="Código econômico ausente na planilha.",
                )
            )
            continue

        empresa, modo = _buscar_empresa_por_linha(db, linha)
        if modo == "ambiguo":
            resultado.ambiguos += 1
            resultado.linhas.append(
                ResultadoLinhaPanambi(
                    linha=linha.linha,
                    cadastro_economico=linha.cadastro_economico,
                    razao_social=linha.razao_social,
                    cnpj=linha.cnpj,
                    status="Ambíguo",
                    mensagem="Mais de uma empresa compatível (nome/CNPJ parcial).",
                )
            )
            continue

        if modo == "cnpj_incompativel":
            resultado.sem_vinculo += 1
            resultado.linhas.append(
                ResultadoLinhaPanambi(
                    linha=linha.linha,
                    cadastro_economico=linha.cadastro_economico,
                    razao_social=linha.razao_social,
                    cnpj=linha.cnpj_mascarado or linha.cnpj,
                    status="CNPJ incompatível",
                    mensagem="Nome encontrado, mas CNPJ parcial não confere.",
                )
            )
            continue

        if not empresa:
            resultado.sem_vinculo += 1
            resultado.linhas.append(
                ResultadoLinhaPanambi(
                    linha=linha.linha,
                    cadastro_economico=linha.cadastro_economico,
                    razao_social=linha.razao_social,
                    cnpj=linha.cnpj_mascarado or linha.cnpj,
                    status="Sem vínculo",
                    mensagem="Empresa não encontrada no cadastro.",
                )
            )
            continue

        ja_tinha = bool(empresa.cadastro_economico)
        aplicar_cadastro_em_empresa(empresa, linha)
        db.commit()

        if ja_tinha and empresa.cadastro_economico == linha.cadastro_economico:
            resultado.atualizados += 1
            status = "Atualizado"
        else:
            resultado.vinculados += 1
            status = "Vinculado"

        msg = f"Cadastro {linha.cadastro_economico} aplicado em {empresa.razao_social} ({modo})."

        resultado.linhas.append(
            ResultadoLinhaPanambi(
                linha=linha.linha,
                cadastro_economico=linha.cadastro_economico,
                razao_social=linha.razao_social,
                cnpj=empresa.cnpj,
                status=status,
                mensagem=msg,
                empresa_id=empresa.id,
            )
        )

    return resultado


def importar_carteira_de_arquivo(db: Session, conteudo: bytes) -> ResultadoPanambi:
    formato = detectar_formato_planilha(conteudo)
    if formato == "cnpj":
        raise ValueError(
            "Arquivo não reconhecido como carteira Panambi. "
            "Use o Relatorio.xlsx da prefeitura (Consultar Econômico) "
            "ou uma planilha com colunas CadastroEconomico e CNPJ."
        )
    if formato == "misto":
        linhas = ler_linhas_mistas(conteudo)
    else:
        linhas = ler_planilha_panambi(conteudo)
    if not linhas:
        raise ValueError("Nenhum cadastro econômico válido encontrado na planilha.")
    return vincular_carteira_panambi(db, linhas)
