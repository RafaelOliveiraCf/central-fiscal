"""Diagnóstico do ambiente e validações antes da captura."""

from __future__ import annotations

import re
import shutil
import sys
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from sqlalchemy.orm import Session

from app.config import (
    DATA_DIR,
    DOCUMENTOS_FISCAIS_DIR,
    DATABASE_URL,
    RUNTIME_MODE,
)
from app.models.captura import TipoDocumento
from app.models.empresa import Empresa, STATUS_CERTIFICADO_VALIDO, StatusCertificado
from app.services.auth.scope import empresas_query
from app.services.certificados.windows import listar_certificados, obter_certificados_contador
from app.services.configuracao.panambi import panambi_configurado
from app.services.empresas.captura import (
    captura_nfe_nacional_selecionada,
    captura_nfe_rs_selecionada,
    captura_nfe_sc_selecionada,
    empresa_elegivel_captura,
    empresa_usa_rota_contador,
    motivo_elegibilidade_captura,
)


@dataclass
class DiagnosticoItem:
    nivel: str  # ok | aviso | erro
    titulo: str
    descricao: str
    acao: str | None = None
    link: str | None = None


@dataclass
class ResultadoDiagnostico:
    pronto: bool
    resumo: str
    itens: list[DiagnosticoItem] = field(default_factory=list)

    def para_dict(self) -> dict:
        contagens = {"ok": 0, "aviso": 0, "erro": 0}
        for item in self.itens:
            contagens[item.nivel] = contagens.get(item.nivel, 0) + 1
        return {
            "pronto": self.pronto,
            "resumo": self.resumo,
            "contagens": contagens,
            "itens": [
                {
                    "nivel": i.nivel,
                    "titulo": i.titulo,
                    "descricao": i.descricao,
                    "acao": i.acao,
                    "link": i.link,
                }
                for i in self.itens
            ],
        }


def _adicionar(itens: list[DiagnosticoItem], item: DiagnosticoItem) -> None:
    itens.append(item)


def _espaco_livre_bytes(caminho: Path) -> int | None:
    try:
        uso = shutil.disk_usage(caminho)
        return int(uso.free)
    except OSError:
        return None


def _formatar_tamanho(bytes_livres: int) -> str:
    gb = bytes_livres / (1024**3)
    if gb >= 1:
        return f"{gb:.1f} GB"
    mb = bytes_livres / (1024**2)
    return f"{mb:.0f} MB"


def validar_competencia(competencia: str) -> str | None:
    """Retorna mensagem de erro ou None se válida."""
    texto = (competencia or "").strip()
    if not re.fullmatch(r"\d{2}/\d{4}", texto):
        return "Informe a competência no formato MM/AAAA (ex.: 08/2026)."
    mes_str, ano_str = texto.split("/")
    mes = int(mes_str)
    ano = int(ano_str)
    if mes < 1 or mes > 12:
        return "O mês da competência deve estar entre 01 e 12."
    if ano < 2006 or ano > datetime.now().year + 1:
        return f"O ano da competência deve estar entre 2006 e {datetime.now().year + 1}."
    return None


def obter_diagnostico(db: Session) -> ResultadoDiagnostico:
    itens: list[DiagnosticoItem] = []

    if sys.platform == "win32":
        _adicionar(
            itens,
            DiagnosticoItem(
                "ok",
                "Sistema operacional",
                "Windows detectado — compatível com leitura de certificados digitais.",
            ),
        )
    else:
        _adicionar(
            itens,
            DiagnosticoItem(
                "aviso",
                "Sistema operacional",
                f"Ambiente {sys.platform}: certificados do Windows podem não funcionar.",
                acao="Use Windows 10 ou superior para operação completa.",
            ),
        )

    db_path = DATA_DIR / "central_fiscal.db"
    if RUNTIME_MODE == "agent":
        usa_sqlite = DATABASE_URL.startswith("sqlite")
        if usa_sqlite:
            _adicionar(
                itens,
                DiagnosticoItem(
                    "erro",
                    "Banco compartilhado (nuvem)",
                    "O agente está usando SQLite local — notas e dashboard no site não sincronizam.",
                    acao="No .env do PC, defina AGENT_USE_LOCAL_DB=0 e DATABASE_URL com o pooler Supabase.",
                ),
            )
        elif "pooler.supabase.com" in DATABASE_URL or "supabase.co" in DATABASE_URL:
            _adicionar(
                itens,
                DiagnosticoItem(
                    "ok",
                    "Banco compartilhado (nuvem)",
                    "Agente conectado ao Supabase — notas consultadas aparecem no dashboard do site.",
                ),
            )
        else:
            _adicionar(
                itens,
                DiagnosticoItem(
                    "aviso",
                    "Banco compartilhado (nuvem)",
                    "DATABASE_URL não parece ser o Supabase — confira se o site e o agente usam o mesmo banco.",
                ),
            )
    elif db_path.is_file():
        _adicionar(
            itens,
            DiagnosticoItem("ok", "Banco de dados", f"Arquivo local encontrado em {db_path.name}."),
        )
    else:
        _adicionar(
            itens,
            DiagnosticoItem(
                "aviso",
                "Banco de dados",
                "Banco ainda não criado — será gerado na primeira execução.",
            ),
        )

    if DOCUMENTOS_FISCAIS_DIR.is_dir():
        _adicionar(
            itens,
            DiagnosticoItem(
                "ok",
                "Pasta de documentos",
                f"XMLs e PDFs serão salvos em «{DOCUMENTOS_FISCAIS_DIR.name}».",
            ),
        )
    else:
        _adicionar(
            itens,
            DiagnosticoItem(
                "erro",
                "Pasta de documentos",
                "A pasta «Documentos Fiscais» não existe ou não pôde ser acessada.",
                acao="Verifique permissões da pasta do projeto.",
            ),
        )

    livre = _espaco_livre_bytes(DOCUMENTOS_FISCAIS_DIR)
    if livre is None:
        _adicionar(
            itens,
            DiagnosticoItem(
                "aviso",
                "Espaço em disco",
                "Não foi possível medir o espaço livre no disco.",
            ),
        )
    elif livre < 500 * 1024 * 1024:
        _adicionar(
            itens,
            DiagnosticoItem(
                "erro",
                "Espaço em disco",
                f"Apenas {_formatar_tamanho(livre)} livres — insuficiente para capturas.",
                acao="Libere pelo menos 500 MB antes de iniciar capturas em lote.",
            ),
        )
    elif livre < 2 * 1024**3:
        _adicionar(
            itens,
            DiagnosticoItem(
                "aviso",
                "Espaço em disco",
                f"{_formatar_tamanho(livre)} livres — recomendado manter pelo menos 2 GB.",
                acao="Considere liberar espaço para capturas grandes.",
            ),
        )
    else:
        _adicionar(
            itens,
            DiagnosticoItem(
                "ok",
                "Espaço em disco",
                f"{_formatar_tamanho(livre)} livres no disco.",
            ),
        )

    try:
        certs = listar_certificados()
        if certs:
            _adicionar(
                itens,
                DiagnosticoItem(
                    "ok",
                    "Certificados no Windows",
                    f"{len(certs)} certificado(s) no repositório.",
                    link="/certificados",
                ),
            )
        else:
            _adicionar(
                itens,
                DiagnosticoItem(
                    "aviso",
                    "Certificados no Windows",
                    "Nenhum certificado encontrado no Windows.",
                    acao="Instale o e-CNPJ/e-CPF e atualize a lista em Certificados.",
                    link="/certificados",
                ),
            )
    except Exception as exc:
        _adicionar(
            itens,
            DiagnosticoItem(
                "aviso",
                "Certificados no Windows",
                f"Não foi possível ler certificados: {exc}",
                acao="Abra Certificados e clique em Atualizar lista.",
                link="/certificados",
            ),
        )

    empresas_ativas = empresas_query(db).order_by(Empresa.razao_social).all()
    elegiveis = [e for e in empresas_ativas if empresa_elegivel_captura(e, db)]
    contadores = obter_certificados_contador(db)

    via_contador_sem_cert = [
        e
        for e in empresas_ativas
        if motivo_elegibilidade_captura(e, db) == "via_contador" and not contadores
    ]
    if via_contador_sem_cert:
        nomes = ", ".join(e.razao_social[:30] for e in via_contador_sem_cert[:3])
        sufixo = f" (+{len(via_contador_sem_cert) - 3})" if len(via_contador_sem_cert) > 3 else ""
        _adicionar(
            itens,
            DiagnosticoItem(
                "erro",
                "Certificado do contador",
                f"{len(via_contador_sem_cert)} empresa(s) RS/SC/Panambi sem certificado do escritório ({nomes}{sufixo}).",
                acao="Marque o certificado do contador na aba Certificados.",
                link="/certificados",
            ),
        )
    elif any(e.usa_rota_contador for e in empresas_ativas):
        _adicionar(
            itens,
            DiagnosticoItem(
                "ok",
                "Certificado do contador",
                "Certificado do escritório configurado para rotas RS/SC.",
                link="/certificados",
            ),
            )

    sem_cert = [
        e for e in empresas_ativas if e.certificado_status == StatusCertificado.NAO_ENCONTRADO.value
    ]
    if sem_cert:
        _adicionar(
            itens,
            DiagnosticoItem(
                "aviso",
                "Empresas sem certificado",
                f"{len(sem_cert)} empresa(s) sem e-CNPJ vinculado (rotas nacionais indisponíveis).",
                link="/certificados",
            ),
        )

    panambi_emps = [e for e in empresas_ativas if e.eh_panambi]
    if panambi_emps:
        if panambi_configurado(db):
            _adicionar(
                itens,
                DiagnosticoItem(
                    "ok",
                    "Panambi (Atende.Net)",
                    f"Credenciais configuradas — {len(panambi_emps)} empresa(s) Panambi cadastrada(s).",
                    link="/certificados#panambi",
                ),
            )
        else:
            _adicionar(
                itens,
                DiagnosticoItem(
                    "erro",
                    "Panambi (Atende.Net)",
                    f"{len(panambi_emps)} empresa(s) Panambi sem credenciais do portal.",
                    acao="Informe usuário e senha em Certificados → Panambi.",
                    link="/certificados#panambi",
                ),
            )

    if elegiveis:
        _adicionar(
            itens,
            DiagnosticoItem(
                "ok",
                "Empresas para captura",
                f"{len(elegiveis)} de {len(empresas_ativas)} empresa(s) ativa(s) elegível(is).",
                link="/captura",
            ),
        )
    elif empresas_ativas:
        _adicionar(
            itens,
            DiagnosticoItem(
                "erro",
                "Empresas para captura",
                "Nenhuma empresa elegível — vincule certificados ou cadastre empresas RS/SC/Panambi.",
                link="/empresas",
            ),
        )
    else:
        _adicionar(
            itens,
            DiagnosticoItem(
                "aviso",
                "Empresas para captura",
                "Nenhuma empresa cadastrada ainda.",
                acao="Cadastre empresas por CNPJ ou importe planilha Excel.",
                link="/empresas",
            ),
        )

    erros = sum(1 for i in itens if i.nivel == "erro")
    avisos = sum(1 for i in itens if i.nivel == "aviso")
    if erros:
        resumo = f"{erros} problema(s) impedem a captura. Corrija antes de iniciar."
        pronto = False
    elif avisos:
        resumo = f"Sistema operacional com {avisos} aviso(s). A captura pode prosseguir."
        pronto = True
    else:
        resumo = "Tudo certo — pronto para capturar notas."
        pronto = True

    return ResultadoDiagnostico(pronto=pronto, resumo=resumo, itens=itens)


def validar_inicio_captura(
    db: Session,
    *,
    competencia: str,
    tipos: list[str],
    empresa_ids: list[int],
) -> tuple[list[str], list[str]]:
    """
    Valida parâmetros antes de iniciar captura.

    Retorna (erros_bloqueantes, avisos).
    """
    erros: list[str] = []
    avisos: list[str] = []

    erro_comp = validar_competencia(competencia)
    if erro_comp:
        erros.append(erro_comp)

    tipos_validos = {t.value for t in TipoDocumento}
    tipos_ok = [t for t in tipos if t in tipos_validos]
    if not tipos_ok:
        erros.append("Selecione ao menos um tipo de documento.")

    if not empresa_ids:
        erros.append("Selecione ao menos uma empresa para consultar.")
        return erros, avisos

    empresas = (
        empresas_query(db)
        .filter(Empresa.id.in_(empresa_ids))
        .order_by(Empresa.razao_social)
        .all()
    )
    if len(empresas) != len(set(empresa_ids)):
        erros.append("Uma ou mais empresas selecionadas não foram encontradas ou estão inativas.")

    empresas = [e for e in empresas if empresa_elegivel_captura(e, db)]
    if not empresas and not erros:
        erros.append(
            "Nenhuma empresa elegível na seleção. "
            "Vincule certificados ou use empresas de RS/SC/Panambi."
        )

    contadores = obter_certificados_contador(db)
    precisa_panambi = TipoDocumento.NFSE_PANAMBI.value in tipos_ok

    for empresa in empresas:
        motivo = motivo_elegibilidade_captura(empresa, db)
        tem_cert = empresa.certificado_status in STATUS_CERTIFICADO_VALIDO

        if motivo == "via_contador" and not contadores:
            erros.append(
                f"{empresa.razao_social}: rota via contador, mas o certificado do escritório "
                "não está marcado em Certificados."
            )

        if TipoDocumento.NFSE.value in tipos_ok or TipoDocumento.CTE.value in tipos_ok:
            if not tem_cert:
                avisos.append(
                    f"{empresa.razao_social}: sem certificado da empresa — "
                    "NFSe/CTe nacionais serão ignorados."
                )

        if captura_nfe_nacional_selecionada(tipos_ok):
            if not tem_cert:
                avisos.append(
                    f"{empresa.razao_social}: sem certificado — NFe nacional será ignorada."
                )
            elif empresa.nfe_nacional_aplicavel and not empresa.nfe_nacional_liberada:
                avisos.append(
                    f"{empresa.razao_social}: NFe nacional bloqueada pela SEFAZ — "
                    "aguarde liberação na coluna Rota nacional (Empresas)."
                )

        if captura_nfe_rs_selecionada(tipos_ok) or captura_nfe_sc_selecionada(tipos_ok):
            uf = (empresa.uf or "").upper()
            if not contadores:
                avisos.append(
                    f"{empresa.razao_social}: rotas RS/SC selecionadas, mas o certificado "
                    "do escritório não está marcado em Certificados."
                )
            elif captura_nfe_rs_selecionada(tipos_ok) and uf != "RS":
                avisos.append(
                    f"{empresa.razao_social}: NFe RS selecionada, mas a empresa não é de RS."
                )
            elif captura_nfe_sc_selecionada(tipos_ok) and uf != "SC":
                avisos.append(
                    f"{empresa.razao_social}: NFe/NFC-e SC selecionada, mas a empresa não é de SC."
                )

        if empresa.certificado_status == StatusCertificado.VENCIDO.value:
            if any(
                t in tipos_ok
                for t in (
                    TipoDocumento.NFSE.value,
                    TipoDocumento.NFE_NACIONAL.value,
                    TipoDocumento.CTE.value,
                )
            ):
                avisos.append(
                    f"{empresa.razao_social}: certificado vencido — rotas nacionais podem falhar."
                )

        if precisa_panambi and empresa.eh_panambi and not empresa.cadastro_economico:
            avisos.append(
                f"{empresa.razao_social}: cadastro econômico Panambi não vinculado — "
                "importe o Relatorio.xlsx da prefeitura."
            )

    if precisa_panambi:
        panambi_na_selecao = [e for e in empresas if e.eh_panambi]
        if panambi_na_selecao and not panambi_configurado(db):
            erros.append(
                "NFSe Panambi selecionada, mas credenciais não configuradas. "
                "Acesse Certificados → Panambi."
            )

    livre = _espaco_livre_bytes(DOCUMENTOS_FISCAIS_DIR)
    if livre is not None:
        if livre < 500 * 1024 * 1024:
            erros.append(
                f"Espaço em disco insuficiente ({_formatar_tamanho(livre)} livres). "
                "Libere pelo menos 500 MB."
            )
        elif livre < 2 * 1024**3:
            avisos.append(
                f"Pouco espaço em disco ({_formatar_tamanho(livre)} livres). "
                "Recomendado manter 2 GB ou mais."
            )

    return erros, avisos
