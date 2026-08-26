# Central Fiscal

Sistema local para escritório contábil: cadastro de empresas, captura de notas fiscais (XML + PDF) e relatório de retenções em Excel.

**Versão:** 1.0.0

Guia completo de instalação para a equipe: **[DISTRIBUICAO.md](DISTRIBUICAO.md)**.

## Requisitos

- Windows 10 ou superior
- Python **3.12** (recomendado). 3.11 e 3.13 funcionam. **Python 3.14 não é suportado.** ([python.org](https://www.python.org/downloads/))
- Certificados digitais instalados no Windows (A1 ou A3/token)
- Conexão com internet para consultas fiscais e APIs de CNPJ

## Instalação rápida

1. Baixe ou clone este repositório
2. Dê duplo clique em **`iniciar.bat`**
3. O navegador abrirá em `http://127.0.0.1:8000`

Na primeira execução, o script cria o ambiente virtual, instala dependências e copia `.env.example` para `.env`.

### Modo nuvem + agente local (escritório)

O site roda em **https://central-fiscal-l7pj.onrender.com**; certificados e captura usam o **conector local** na porta `8765`.

**Instalação única (início automático com o Windows):**

1. Clone o repositório no PC do escritório
2. Dê duplo clique em **`instalar-agente.bat`**
3. Escolha SQLite local ou Supabase compartilhado (mesmo banco da nuvem)
4. Pronto — o agente sobe ao ligar o PC (tarefa `CentralFiscalAgent`)

Comandos:

```bat
instalar-agente.bat                              REM Instalação completa (recomendado)
.venv\Scripts\python.exe scripts\instalar_agente.py status
.venv\Scripts\python.exe scripts\instalar_agente.py uninstall
```

Para uso manual (janela visível, abre o site): **`iniciar.bat`**.

Log do serviço em segundo plano: `data/agente-servico.log`.

### Verificar instalação (CLI)

```bat
.venv\Scripts\python.exe scripts\verificar_instalacao.py
```

O comando checa disco, certificados, Panambi e empresas elegíveis — o mesmo diagnóstico exibido na página de captura.

## Configuração (`.env`)

Edite o arquivo `.env` para ajustar o servidor e chaves opcionais:

| Variável | Uso |
|----------|-----|
| `CNPJ_WS_TOKEN` | [CNPJ.ws](https://www.cnpj.ws/) — cadastro de empresas |
| `CNPJA_API_KEY` | [CNPJa](https://cnpja.com/) — opcional (plano público sem chave) |
| `RECEITAWS_TOKEN` | [ReceitaWS](https://receitaws.com.br/) |
| `NFSE_PANAMBI_USERNAME` / `PASSWORD` | Credenciais Atende.Net (ou configure na interface) |
| `PORT` | Porta do servidor (padrão 8000) |

Sem chaves no `.env`, o sistema usa o **limite público** de CNPJa, Brasil API e CNPJ.ws. Chaves opcionais aumentam o limite diário.

## Fluxo de trabalho

1. **Empresas** — cadastre por CNPJ ou importe planilha Excel em lote
2. **Certificados** — atualize a lista do Windows, vincule e-CNPJ às empresas e marque o certificado do contador (RS/SC)
3. **Panambi** — para clientes de Panambi/RS, importe o `Relatorio.xlsx` e configure usuário/senha do Atende.Net
4. **Notas Fiscais** (`/captura`) — selecione competência, tipos de documento e empresas; acompanhe o progresso em tempo real
5. **Relatórios** — gere Excel de retenções (IRRF, CSLL, PIS, COFINS, INSS, ISS) por competência
6. **Dashboard** — visão geral de certificados, rotas e ranking de faturamento

## Tipos de documento na captura

| Tipo | Rota | Certificado |
|------|------|-------------|
| NFSe Nacional | Portal ADN | e-CNPJ da empresa |
| NFSe Panambi | Atende.Net | Credenciais Panambi + cadastro econômico |
| NFe / NFC-e | Nacional + RS/SC | Empresa (nacional) ou contador (RS/SC) |
| CTe Nacional | SEFAZ | e-CNPJ da empresa |

Falhas em uma rota não interrompem as demais na mesma empresa.

## Dados locais

| Pasta / arquivo | Conteúdo |
|-----------------|----------|
| `data/central_fiscal.db` | Banco SQLite (empresas, jobs, configurações) |
| `Documentos Fiscais/` | XMLs e PDFs organizados por empresa |

Nada é enviado para servidores externos além das APIs fiscais e de CNPJ.

## Comandos úteis

```bat
iniciar.bat              REM Primeira vez ou após reiniciar o PC
reiniciar.bat            REM Após alterações no código
encerrar_servidor.bat    REM Encerra instâncias na porta 8000/8001

.venv\Scripts\python.exe scripts\gerar_relatorio_retencoes.py --help
.venv\Scripts\python.exe scripts\verificar_instalacao.py
```

## Solução de problemas

| Sintoma | O que fazer |
|---------|-------------|
| Página mostra dados antigos | Execute `encerrar_servidor.bat` e depois `reiniciar.bat` (evita várias instâncias na mesma porta) |
| Nenhuma empresa elegível | Vincule certificados em **Certificados** ou cadastre empresas de RS/SC/Panambi |
| RS/SC não consulta | Marque o certificado do **contador** na aba Certificados |
| Panambi falha | Configure credenciais em Certificados → Panambi e importe o Relatorio.xlsx |
| NFSe ADN com limite | Aguarde — o sistema pausa e retoma automaticamente (erro 429) |
| SEFAZ cStat 656 | Aguarde ~1 hora antes de nova consulta NFe (consumo indevido) |
| Certificado vencido | Renove o e-CNPJ e clique em **Atualizar lista** em Certificados |
| Python 3.14 / erro SQLAlchemy | Instale Python 3.12, `git pull`, apague `.venv`, rode `iniciar.bat` |

O painel **Diagnóstico do sistema** em `/captura` resume o estado atual e indica correções.

## Páginas principais

- `/` — Dashboard analítico
- `/empresas` — Cadastro e importação em lote
- `/certificados` — Certificados Windows, contador e Panambi
- `/captura` — Captura de notas fiscais
- `/relatorios` — Relatório Excel de retenções

## API interna

- `GET /api/sistema/diagnostico` — diagnóstico do ambiente
- `GET /api/relatorios/retencoes` — download do Excel de retenções
