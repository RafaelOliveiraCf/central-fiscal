"""Cadastro e importação em lote de empresas."""

import asyncio
import re
from dataclasses import dataclass, field
from io import BytesIO

from openpyxl import Workbook, load_workbook
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import CNPJ_LOTE_INTERVALO, CNPJ_LOTE_RETRY_INTERVALO, CNPJ_LOTE_RETRY_PASSOS
from app.models.empresa import Empresa, formatar_cnpj, limpar_cnpj
from app.services.auth.scope import empresas_query, get_usuario_id
from app.services.certificados.windows import vincular_certificado_empresa
from app.services.cnpj.consulta import (
    CnpjConsultaError,
    consultar_cnpj,
    listar_providers_habilitados,
    validar_cnpj,
)
from app.services.panambi.carteira import (
    ResultadoPanambi,
    aplicar_cadastro_em_empresa,
    detectar_formato_planilha,
    importar_carteira_de_arquivo,
    ler_linhas_mistas,
    ler_planilha_panambi,
    vincular_carteira_panambi,
)

COLUNAS_CNPJ = ("cnpj", "cnpj/cpf", "cnpj cpf", "documento", "cgc")


@dataclass
class ResultadoLinha:
    linha: int
    cnpj: str
    cnpj_formatado: str
    razao_social: str | None
    status: str
    mensagem: str
    cadastro_economico: str | None = None


@dataclass
class ResultadoLote:
    total_linhas: int
    cadastradas: int
    reativadas: int
    ja_existiam: int
    erros: int
    linhas: list[ResultadoLinha]
    formato: str = "cnpj"
    panambi: ResultadoPanambi | None = None


def _normalizar_cabecalho(valor) -> str:
    if valor is None:
        return ""
    return re.sub(r"\s+", " ", str(valor).strip().lower())


def extrair_cnpjs_do_excel(conteudo: bytes) -> list[tuple[int, str]]:
    """Retorna lista de (número da linha, cnpj_limpo) encontrados no Excel."""
    wb = load_workbook(BytesIO(conteudo), read_only=True, data_only=True)
    ws = wb.active
    if ws is None:
        raise ValueError("Planilha Excel vazia.")

    linhas = list(ws.iter_rows(values_only=True))
    if not linhas:
        raise ValueError("Planilha Excel sem dados.")

    coluna_cnpj = 0
    inicio = 0

    primeira = [_normalizar_cabecalho(c) for c in linhas[0]]
    for idx, nome in enumerate(primeira):
        if nome in COLUNAS_CNPJ or "cnpj" in nome:
            coluna_cnpj = idx
            inicio = 1
            break

    resultado: list[tuple[int, str]] = []
    vistos: set[str] = set()

    for i, row in enumerate(linhas[inicio:], start=inicio + 1):
        if not row or coluna_cnpj >= len(row):
            continue
        bruto = row[coluna_cnpj]
        if bruto is None or str(bruto).strip() == "":
            continue
        cnpj = limpar_cnpj(str(bruto))
        if len(cnpj) != 14:
            continue
        if cnpj in vistos:
            continue
        vistos.add(cnpj)
        resultado.append((i, cnpj))

    wb.close()
    if not resultado:
        raise ValueError(
            "Nenhum CNPJ válido encontrado. Use uma coluna chamada 'CNPJ' com 14 dígitos."
        )
    return resultado


def gerar_modelo_excel() -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = "Empresas"
    ws.append(["CNPJ", "CadastroEconomico", "Serie"])
    ws.append(["00.000.000/0000-00", "12345", "1"])
    ws.append(["00000000000000", "", "1"])
    ws.column_dimensions["A"].width = 22
    ws.column_dimensions["B"].width = 18
    ws.column_dimensions["C"].width = 8

    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _aplicar_dados_api(empresa: Empresa, dados) -> None:
    empresa.razao_social = dados.razao_social
    empresa.nome_fantasia = dados.nome_fantasia
    empresa.logradouro = dados.logradouro
    empresa.numero = dados.numero
    empresa.complemento = dados.complemento
    empresa.bairro = dados.bairro
    empresa.municipio = dados.municipio
    empresa.uf = dados.uf
    empresa.cep = dados.cep
    empresa.cnae = dados.cnae
    empresa.situacao_cadastral = dados.situacao_cadastral
    empresa.codigo_municipio = dados.codigo_municipio
    empresa.inscricao_estadual = dados.inscricao_estadual
    empresa.situacao_inscricao_estadual = dados.situacao_inscricao_estadual
    empresa.api_fonte = dados.api_fonte


async def salvar_empresa_por_cnpj(
    db: Session,
    cnpj_input: str,
    *,
    atualizar_existente: bool = True,
    provider_preferido: str | None = None,
    sincronizar_nfe: bool = True,
) -> tuple[Empresa | None, str, str]:
    """
    Cadastra ou atualiza empresa pelo CNPJ.
    Retorna (empresa, status, mensagem).
    status: criada | reativada | existente | erro
    """
    try:
        cnpj_limpo = validar_cnpj(cnpj_input)
    except CnpjConsultaError as e:
        return None, "erro", str(e)

    uid = get_usuario_id()

    existente = (
        empresas_query(db, ativo=None).filter(Empresa.cnpj == cnpj_limpo).first()
        if uid is not None
        else db.query(Empresa).filter_by(cnpj=cnpj_limpo).first()
    )
    if existente and existente.ativo and not atualizar_existente:
        return existente, "existente", "Já cadastrada"

    try:
        dados = await consultar_cnpj(cnpj_limpo, provider_preferido=provider_preferido)
    except CnpjConsultaError as e:
        return None, "erro", str(e)

    if existente:
        empresa = existente
        status = "reativada" if not existente.ativo else "atualizada"
        empresa.ativo = True
    else:
        empresa = Empresa(cnpj=cnpj_limpo, usuario_id=uid)
        db.add(empresa)
        status = "criada"

    _aplicar_dados_api(empresa, dados)

    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        empresa = (
            empresas_query(db, ativo=None).filter(Empresa.cnpj == cnpj_limpo).first()
            if uid is not None
            else db.query(Empresa).filter_by(cnpj=cnpj_limpo).first()
        )
        if empresa:
            return empresa, "existente", "Já cadastrada"
        return None, "erro", "Erro ao salvar no banco de dados"

    db.refresh(empresa)

    try:
        vincular_certificado_empresa(db, empresa)
    except Exception:
        pass

    db.refresh(empresa)
    if (
        sincronizar_nfe
        and status in ("criada", "reativada")
        and empresa.nfe_nacional_aplicavel
    ):
        try:
            from app.services.empresas.nfe_nacional_sync import sincronizar_ao_cadastrar

            sync_msg = sincronizar_ao_cadastrar(db, empresa)
            if status == "criada":
                return empresa, status, f"OK — {sync_msg}"
            return empresa, status, f"Reativada — {sync_msg}"
        except Exception as exc:
            if status == "criada":
                return empresa, status, f"OK (sync NSU pendente: {exc})"
            return empresa, status, f"Reativada (sync NSU pendente: {exc})"

    if status == "atualizada":
        return empresa, "existente", "Dados atualizados"

    return empresa, status, "OK"


def _status_label(status: str) -> str:
    if status == "criada":
        return "Cadastrada"
    if status == "reativada":
        return "Reativada"
    if status in ("existente", "atualizada"):
        return "Já existia"
    return "Erro"


async def _importar_cnpjs_rotativo(
    db: Session,
    cnpjs: list[tuple[int, str]],
    *,
    panambi_por_cnpj: dict | None = None,
    intervalo_segundos: float | None = None,
) -> tuple[list[ResultadoLinha], int, int, int, int]:
    """
    Importa CNPJs distribuindo consultas entre as APIs disponíveis.
    Repete passagens para os que falharam por limite de API.
    """
    intervalo = intervalo_segundos if intervalo_segundos is not None else CNPJ_LOTE_INTERVALO
    providers = listar_providers_habilitados()
    pendente = list(cnpjs)
    por_cnpj: dict[str, ResultadoLinha] = {}
    cadastradas = reativadas = ja_existiam = erros = 0

    def _ajustar_contagem(label: str, delta: int) -> None:
        nonlocal cadastradas, reativadas, ja_existiam, erros
        if label == "Cadastrada":
            cadastradas += delta
        elif label == "Reativada":
            reativadas += delta
        elif label == "Já existia":
            ja_existiam += delta
        elif label == "Erro":
            erros += delta

    for passe in range(max(1, CNPJ_LOTE_RETRY_PASSOS)):
        if not pendente:
            break
        falhas: list[tuple[int, str]] = []

        for idx, (num_linha, cnpj) in enumerate(pendente):
            if idx > 0 or passe > 0:
                await asyncio.sleep(intervalo)

            provider = providers[idx % len(providers)] if providers else None
            empresa, status, mensagem = await salvar_empresa_por_cnpj(
                db,
                cnpj,
                atualizar_existente=True,
                provider_preferido=provider,
                sincronizar_nfe=False,
            )
            cnpj_fmt = formatar_cnpj(cnpj)
            cadastro_aplicado: str | None = None

            if empresa and panambi_por_cnpj and cnpj in panambi_por_cnpj:
                linha_p = panambi_por_cnpj[cnpj]
                if linha_p.cadastro_economico:
                    aplicar_cadastro_em_empresa(empresa, linha_p)
                    db.commit()
                    cadastro_aplicado = linha_p.cadastro_economico
                    mensagem = f"{mensagem} — cadastro {linha_p.cadastro_economico}"

            label = _status_label(status)
            anterior = por_cnpj.get(cnpj)
            if anterior is None:
                _ajustar_contagem(label, 1)
            elif anterior.status != label:
                _ajustar_contagem(anterior.status, -1)
                _ajustar_contagem(label, 1)

            por_cnpj[cnpj] = ResultadoLinha(
                linha=num_linha,
                cnpj=cnpj,
                cnpj_formatado=cnpj_fmt,
                razao_social=empresa.razao_social if empresa else None,
                status=label,
                mensagem=mensagem,
                cadastro_economico=cadastro_aplicado or (
                    anterior.cadastro_economico if anterior else None
                ),
            )

            if status == "erro":
                falhas.append((num_linha, cnpj))

        if falhas and passe + 1 < CNPJ_LOTE_RETRY_PASSOS:
            await asyncio.sleep(CNPJ_LOTE_RETRY_INTERVALO)
        pendente = falhas

    linhas_resultado = sorted(por_cnpj.values(), key=lambda r: r.linha)
    return linhas_resultado, cadastradas, reativadas, ja_existiam, erros


async def _importar_cnpjs_com_panambi_opcional(
    db: Session,
    conteudo: bytes,
    *,
    intervalo_segundos: float,
    formato: str,
) -> ResultadoLote:
    linhas_panambi = ler_linhas_mistas(conteudo) if formato == "misto" else []
    cnpjs = extrair_cnpjs_do_excel(conteudo)

    panambi_por_cnpj = {linha.cnpj: linha for linha in linhas_panambi if linha.cnpj}
    linhas_resultado, cadastradas, reativadas, ja_existiam, erros = await _importar_cnpjs_rotativo(
        db,
        cnpjs,
        panambi_por_cnpj=panambi_por_cnpj,
        intervalo_segundos=intervalo_segundos,
    )

    panambi_resultado: ResultadoPanambi | None = None
    if formato == "misto":
        sem_cnpj = [linha for linha in linhas_panambi if not linha.cnpj]
        if sem_cnpj:
            panambi_resultado = vincular_carteira_panambi(db, sem_cnpj)

    return ResultadoLote(
        total_linhas=len(cnpjs),
        cadastradas=cadastradas,
        reativadas=reativadas,
        ja_existiam=ja_existiam,
        erros=erros,
        linhas=linhas_resultado,
        formato=formato,
        panambi=panambi_resultado,
    )


async def _importar_planilha_panambi(
    db: Session,
    conteudo: bytes,
    *,
    intervalo_segundos: float,
) -> ResultadoLote:
    linhas = ler_planilha_panambi(conteudo)
    if not linhas:
        raise ValueError("Nenhum cadastro econômico válido encontrado na planilha Panambi.")

    com_cnpj = [linha for linha in linhas if linha.cnpj]
    cnpjs_planilha = [(linha.linha, linha.cnpj) for linha in com_cnpj]
    panambi_map = {linha.cnpj: linha for linha in com_cnpj}

    linhas_resultado, cadastradas, reativadas, ja_existiam, erros = await _importar_cnpjs_rotativo(
        db,
        cnpjs_planilha,
        panambi_por_cnpj=panambi_map,
        intervalo_segundos=intervalo_segundos,
    )

    for item in linhas_resultado:
        if not item.razao_social and item.cnpj in panambi_map:
            item.razao_social = panambi_map[item.cnpj].razao_social

    sem_cnpj = [linha for linha in linhas if not linha.cnpj]
    panambi_resultado = vincular_carteira_panambi(db, sem_cnpj) if sem_cnpj else None

    if not com_cnpj and panambi_resultado:
        return ResultadoLote(
            total_linhas=panambi_resultado.total_linhas,
            cadastradas=0,
            reativadas=0,
            ja_existiam=0,
            erros=0,
            linhas=[],
            formato="panambi",
            panambi=panambi_resultado,
        )

    return ResultadoLote(
        total_linhas=len(linhas),
        cadastradas=cadastradas,
        reativadas=reativadas,
        ja_existiam=ja_existiam,
        erros=erros,
        linhas=linhas_resultado,
        formato="panambi",
        panambi=panambi_resultado,
    )


async def importar_empresas_lote(
    db: Session,
    conteudo: bytes,
    *,
    intervalo_segundos: float | None = None,
) -> ResultadoLote:
    intervalo = intervalo_segundos if intervalo_segundos is not None else CNPJ_LOTE_INTERVALO
    formato = detectar_formato_planilha(conteudo)

    if formato == "panambi":
        return await _importar_planilha_panambi(
            db, conteudo, intervalo_segundos=intervalo
        )

    if formato == "misto":
        return await _importar_cnpjs_com_panambi_opcional(
            db, conteudo, intervalo_segundos=intervalo, formato=formato
        )

    cnpjs = extrair_cnpjs_do_excel(conteudo)
    linhas_resultado, cadastradas, reativadas, ja_existiam, erros = await _importar_cnpjs_rotativo(
        db,
        cnpjs,
        intervalo_segundos=intervalo,
    )

    return ResultadoLote(
        total_linhas=len(cnpjs),
        cadastradas=cadastradas,
        reativadas=reativadas,
        ja_existiam=ja_existiam,
        erros=erros,
        linhas=linhas_resultado,
        formato="cnpj",
    )


def importar_panambi_pos_cadastro(db: Session, conteudo: bytes) -> ResultadoPanambi:
    """Vincula cadastros econômicos a empresas já cadastradas (Relatorio.xlsx)."""
    return importar_carteira_de_arquivo(db, conteudo)


@dataclass
class ResultadoAtualizacaoCadastro:
    total: int
    atualizadas: int
    erros: int
    mensagens_erro: list[str] = field(default_factory=list)


async def atualizar_cadastro_todas_empresas(
    db: Session,
    *,
    intervalo_segundos: float = 1.5,
) -> ResultadoAtualizacaoCadastro:
    """Reconsulta CNPJ na API e atualiza todas as empresas ativas."""
    empresas = empresas_query(db).order_by(Empresa.razao_social).all()
    providers = listar_providers_habilitados()
    intervalo = intervalo_segundos if intervalo_segundos is not None else CNPJ_LOTE_INTERVALO

    atualizadas = 0
    erros = 0
    mensagens_erro: list[str] = []

    for idx, empresa in enumerate(empresas):
        if idx > 0:
            await asyncio.sleep(intervalo)

        provider = providers[idx % len(providers)] if providers else None
        _, status, mensagem = await salvar_empresa_por_cnpj(
            db,
            empresa.cnpj,
            atualizar_existente=True,
            provider_preferido=provider,
            sincronizar_nfe=False,
        )
        if status == "erro":
            erros += 1
            if len(mensagens_erro) < 5:
                mensagens_erro.append(f"{formatar_cnpj(empresa.cnpj)}: {mensagem}")
        else:
            atualizadas += 1

    return ResultadoAtualizacaoCadastro(
        total=len(empresas),
        atualizadas=atualizadas,
        erros=erros,
        mensagens_erro=mensagens_erro,
    )
