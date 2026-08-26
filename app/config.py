from pathlib import Path

from dotenv import load_dotenv
import os

from app.database_url import normalize_database_url

load_dotenv()

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
DATA_DIR.mkdir(exist_ok=True)

DOCUMENTOS_FISCAIS_DIR = BASE_DIR / "Documentos Fiscais"
DOCUMENTOS_FISCAIS_DIR.mkdir(exist_ok=True)

RUNTIME_MODE = os.getenv("RUNTIME_MODE", "full").strip().lower()
if RUNTIME_MODE not in ("full", "cloud", "agent"):
    RUNTIME_MODE = "full"


def _resolve_database_url() -> str:
    sqlite_url = f"sqlite:///{DATA_DIR / 'central_fiscal.db'}"
    explicit = os.getenv("DATABASE_URL", "").strip()
    use_local = os.getenv("AGENT_USE_LOCAL_DB", "").strip().lower() in ("1", "true", "yes")

    if RUNTIME_MODE == "agent":
        if use_local or not explicit:
            return sqlite_url
        return normalize_database_url(
            explicit,
            pooler_region=os.getenv("SUPABASE_POOLER_REGION", "us-east-1"),
            pooler_port=int(os.getenv("SUPABASE_POOLER_PORT", "6543")),
        )

    if explicit:
        return normalize_database_url(
            explicit,
            pooler_region=os.getenv("SUPABASE_POOLER_REGION", "us-east-1"),
            pooler_port=int(os.getenv("SUPABASE_POOLER_PORT", "6543")),
        )
    return sqlite_url


DATABASE_URL = _resolve_database_url()

CLOUD_ORIGIN = os.getenv("CLOUD_ORIGIN", "https://central-fiscal.onrender.com").rstrip("/")
AGENT_HOST = os.getenv("AGENT_HOST", "127.0.0.1")
AGENT_PORT = int(os.getenv("AGENT_PORT", "8765"))
LOCAL_AGENT_URL = os.getenv("LOCAL_AGENT_URL", f"http://{AGENT_HOST}:{AGENT_PORT}").rstrip("/")

SECRET_KEY = os.getenv("SECRET_KEY", "altere-esta-chave-em-producao-central-fiscal")
SESSION_MAX_AGE = int(os.getenv("SESSION_MAX_AGE", str(60 * 60 * 24 * 7)))  # 7 dias

HOST = os.getenv("HOST", "127.0.0.1")
PORT = int(os.getenv("PORT", "8000"))

CNPJ_WS_TOKEN = os.getenv("CNPJ_WS_TOKEN", "")
CNPJA_API_KEY = os.getenv("CNPJA_API_KEY", "")
RECEITAWS_TOKEN = os.getenv("RECEITAWS_TOKEN", "")

# Importação em lote — distribuição entre APIs de CNPJ
CNPJ_LOTE_INTERVALO = float(os.getenv("CNPJ_LOTE_INTERVALO", "0.4"))
CNPJ_LOTE_RETRY_PASSOS = int(os.getenv("CNPJ_LOTE_RETRY_PASSOS", "4"))
CNPJ_LOTE_RETRY_INTERVALO = float(os.getenv("CNPJ_LOTE_RETRY_INTERVALO", "90"))
CNPJ_WS_COOLDOWN_429 = float(os.getenv("CNPJ_WS_COOLDOWN_429", "3600"))
CNPJ_CNPJA_COOLDOWN_429 = float(os.getenv("CNPJ_CNPJA_COOLDOWN_429", "600"))
CNPJ_RECEITAWS_INTERVALO = float(os.getenv("CNPJ_RECEITAWS_INTERVALO", "21"))
CNPJ_RECEITAWS_COOLDOWN_429 = float(os.getenv("CNPJ_RECEITAWS_COOLDOWN_429", "120"))
CNPJ_BRASILAPI_INTERVALO = float(os.getenv("CNPJ_BRASILAPI_INTERVALO", "1.0"))
CNPJ_BRASILAPI_COOLDOWN_429 = float(os.getenv("CNPJ_BRASILAPI_COOLDOWN_429", "300"))

CAPTURA_MAX_WORKERS = int(os.getenv("CAPTURA_MAX_WORKERS", "20"))
CAPTURA_PDF_WORKERS = int(os.getenv("CAPTURA_PDF_WORKERS", "10"))
CAPTURA_NFE_MAX_LOTES = int(os.getenv("CAPTURA_NFE_MAX_LOTES", "50"))
# Pausa entre lotes DistDFe NFe — reduz risco de cStat 656 (consumo indevido)
CAPTURA_NFE_INTERVALO_LOTES = float(os.getenv("CAPTURA_NFE_INTERVALO_LOTES", "10"))
# Após sync de NSU (656 com ultNSU retornado), aguarda antes da consulta de captura
CAPTURA_NFE_INTERVALO_POS_SYNC = float(os.getenv("CAPTURA_NFE_INTERVALO_POS_SYNC", "60"))
# Pausa entre lotes DistDFe CTe (CTeDownloader usa 2s)
CAPTURA_CTE_INTERVALO_LOTES = float(os.getenv("CAPTURA_CTE_INTERVALO_LOTES", "2"))
# Rotas especiais RS/SC (contador) — SIEG usa 5s entre páginas
CAPTURA_RS_INTERVALO_LOTES = float(os.getenv("CAPTURA_RS_INTERVALO_LOTES", "5"))
CAPTURA_SC_INTERVALO_LOTES = float(os.getenv("CAPTURA_SC_INTERVALO_LOTES", "5"))
# Panambi: máximo de números consultados por execução de captura (para até 40 vazios seguidos).
CAPTURA_PANAMBI_MAX_NUMEROS = int(os.getenv("CAPTURA_PANAMBI_MAX_NUMEROS", "1200"))
CAPTURA_PANAMBI_EMPTY_STREAK = int(os.getenv("CAPTURA_PANAMBI_EMPTY_STREAK", "40"))
CAPTURA_RETRY_BACKOFF = [5, 15, 45]

# NFSe ADN — limites conservadores (API retorna 429 com muitas requisições paralelas)
CAPTURA_NFSE_MAX_WORKERS = int(os.getenv("CAPTURA_NFSE_MAX_WORKERS", "1"))
CAPTURA_NFSE_INTERVALO = float(os.getenv("CAPTURA_NFSE_INTERVALO", "5.0"))
CAPTURA_NFSE_MAX_RETRIES = int(os.getenv("CAPTURA_NFSE_MAX_RETRIES", "20"))
CAPTURA_NFSE_TIMEOUT_EMPRESA = int(os.getenv("CAPTURA_NFSE_TIMEOUT_EMPRESA", "7200"))
CAPTURA_NFSE_COOLDOWN_MIN = float(os.getenv("CAPTURA_NFSE_COOLDOWN_MIN", "120.0"))
CAPTURA_NFSE_COOLDOWN_MAX = float(os.getenv("CAPTURA_NFSE_COOLDOWN_MAX", "3600.0"))
# Manual ADN: aguardar 1h quando não há mais documentos (ultNSU = maxNSU)
CAPTURA_NFSE_INTERVALO_SEM_DOCS = int(os.getenv("CAPTURA_NFSE_INTERVALO_SEM_DOCS", "3600"))
CAPTURA_NFSE_RETRY_BACKOFF = [120, 180, 300, 600, 900, 1200, 1800, 2400, 3000, 3600]

# Ambiente fiscal: 1=produção, 2=homologação
NFE_TP_AMB = os.getenv("NFE_TP_AMB", "1")

NFE_DIST_DFE_URL = os.getenv(
    "NFE_DIST_DFE_URL",
    "https://www1.nfe.fazenda.gov.br/NFeDistribuicaoDFe/NFeDistribuicaoDFe.asmx",
)
NFE_RECEPCAO_EVENTO_URL = os.getenv(
    "NFE_RECEPCAO_EVENTO_URL",
    (
        "https://www.nfe.fazenda.gov.br/NFeRecepcaoEvento4/NFeRecepcaoEvento4.asmx"
        if NFE_TP_AMB == "1"
        else "https://hom.nfe.fazenda.gov.br/NFeRecepcaoEvento4/NFeRecepcaoEvento4.asmx"
    ),
)
# Pausa entre eventos de ciência (210210) — evita bloqueio por consumo indevido
CAPTURA_NFE_INTERVALO_CIENCIA = float(os.getenv("CAPTURA_NFE_INTERVALO_CIENCIA", "2"))
# Máximo de ciências por execução de captura (resumos resNFe)
CAPTURA_NFE_MAX_CIENCIAS = int(os.getenv("CAPTURA_NFE_MAX_CIENCIAS", "30"))
# Após sync de NSU no cadastro, aguarda antes de liberar consulta NFe nacional (90 min)
NFE_NACIONAL_COOLDOWN_SEG = int(os.getenv("NFE_NACIONAL_COOLDOWN_SEG", "5400"))
CTE_DIST_DFE_URL = os.getenv(
    "CTE_DIST_DFE_URL",
    "https://www1.cte.fazenda.gov.br/CTeDistribuicaoDFe/CTeDistribuicaoDFe.asmx",
)
NFE_RS_DIST_URL = os.getenv(
    "NFE_RS_DIST_URL",
    "https://dfe-servico.svrs.rs.gov.br/WS/NFeIntegracao/NFeIntegracao.asmx"
    if NFE_TP_AMB == "1"
    else "https://dfe-servico-homologacao.svrs.rs.gov.br/WS/NFeIntegracao/NFeIntegracao.asmx",
)
NFE_SC_DIST_URL = os.getenv(
    "NFE_SC_DIST_URL",
    "https://satnfe.sef.sc.gov.br/ws/distribuicao/nfedownloadV2.asmx"
    if NFE_TP_AMB == "1"
    else "https://hom.satnfe.sef.sc.gov.br/ws/distribuicao/nfedownloadV2.asmx",
)
NFCE_SC_DIST_URL = os.getenv(
    "NFCE_SC_DIST_URL",
    "https://dfe.sat.sef.sc.gov.br/nfce/ws/distribuicao/DistribuicaoNfceDownload.asmx"
    if NFE_TP_AMB == "1"
    else "https://hom.dfe.sat.sef.sc.gov.br/nfce/ws/distribuicao/DistribuicaoNfceDownload.asmx",
)
NFSE_PANAMBI_ENDPOINT = os.getenv(
    "NFSE_PANAMBI_ENDPOINT",
    "https://ws-panambi.atende.net/atende.php?pg=rest&service=WNERestServiceNFSe&cidade=padrao",
)
NFSE_PANAMBI_USERNAME = os.getenv("NFSE_PANAMBI_USERNAME", "")
NFSE_PANAMBI_PASSWORD = os.getenv("NFSE_PANAMBI_PASSWORD", "")
NFSE_PANAMBI_CADASTRO = os.getenv("NFSE_PANAMBI_CADASTRO", "")
NFSE_PANAMBI_SERIE = os.getenv("NFSE_PANAMBI_SERIE", "1")
NFSE_PANAMBI_START_NUMBER = int(os.getenv("NFSE_PANAMBI_START_NUMBER", "1"))
# ADN — distribuição de DF-e para contribuintes (REST/JSON, não SOAP/SEFIN)
NFSE_ADN_BASE_URL = os.getenv(
    "NFSE_ADN_BASE_URL",
    (
        "https://adn.nfse.gov.br/contribuintes"
        if NFE_TP_AMB == "1"
        else "https://adn.producaorestrita.nfse.gov.br/contribuintes"
    ),
)
