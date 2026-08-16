# Checklist — Distribuição Central Fiscal (v1.0.0)

Guia para publicar o repositório no GitHub e instalar em cada PC do escritório.

---

## 1. Antes de publicar (responsável técnico)

- [ ] **Repositório privado** no GitHub (dados fiscais e lógica interna)
- [ ] `.gitignore` cobre: `.env`, `.venv/`, `data/`, `Documentos Fiscais/`, `*.db`, `*.log`
- [ ] **Nenhum** `.env`, certificado `.pfx`, XML/PDF ou banco SQLite no commit
- [ ] `.env.example` atualizado (sem valores reais)
- [ ] `README.md` e este arquivo revisados
- [ ] Tag de release: `v1.0.0`
- [ ] (Opcional) ZIP da release para quem não usa Git

### Verificar localmente antes do push

```bat
git status
git check-ignore -v .env data .venv "Documentos Fiscais"
.venv\Scripts\python.exe scripts\verificar_instalacao.py
```

Nenhum arquivo sensível deve aparecer em `git status`.

---

## 2. Criar / atualizar o repositório no GitHub

```bat
cd "C:\Users\Maria Eduarda\Desktop\CENTRAL FISCAL"
git init
git add .
git commit -m "feat: Central Fiscal v1.0.0 — captura, relatórios e diagnóstico"
gh auth login
gh repo create central-fiscal --private --source=. --remote=origin --push
git tag v1.0.0
git push origin v1.0.0
```

**Repositório atual:** https://github.com/RafaelOliveiraCf/central-fiscal (privado)

> Se o repositório já existir: `git remote add origin https://github.com/RafaelOliveiraCf/central-fiscal.git` e `git push -u origin main`.

---

## 3. Instalação em cada colaborador (Windows)

### Requisitos

- Windows 10+
- Python 3.11+ ([python.org](https://www.python.org/downloads/)) — marcar **“Add Python to PATH”**
- Certificados digitais no Windows (A1 ou A3/token)
- Git ([git-scm.com](https://git-scm.com/)) ou download do ZIP da release

### Passo a passo

1. [ ] Clonar: `git clone https://github.com/RafaelOliveiraCf/central-fiscal.git`
2. [ ] Entrar na pasta e dar duplo clique em **`iniciar.bat`**
3. [ ] Copiar `.env.example` → `.env` (o `iniciar.bat` faz isso na 1ª vez)
4. [ ] (Opcional) Preencher chaves de CNPJ no `.env`
5. [ ] Abrir `http://127.0.0.1:8000`
6. [ ] **Certificados** → Atualizar lista → vincular e-CNPJ e marcar certificado do contador (RS/SC)
7. [ ] **Empresas** → cadastrar ou importar planilha
8. [ ] **Captura** → conferir painel **Diagnóstico do sistema** → iniciar captura
9. [ ] Rodar diagnóstico CLI: `.venv\Scripts\python.exe scripts\verificar_instalacao.py`

### Atualizar para versão nova

```bat
git pull
reiniciar.bat
```

---

## 4. O que NÃO vai para o GitHub

| Item | Motivo |
|------|--------|
| `data/central_fiscal.db` | Cadastro local de empresas e jobs |
| `Documentos Fiscais/` | XMLs e PDFs dos clientes |
| `.env` | Tokens e senhas |
| `.venv/` | Ambiente Python (recriado pelo `iniciar.bat`) |
| Certificados `.pfx` | Segurança — ficam só no Windows |

Cada colaborador mantém **dados e certificados na própria máquina**.

---

## 5. O que NÃO fazer

- [ ] **Não** deploy na Vercel/Render — o sistema exige certificados Windows e disco local
- [ ] **Não** commitar `.env` ou documentos fiscais
- [ ] **Não** compartilhar repositório público sem revisar o código

---

## 6. Suporte rápido

| Problema | Ação |
|----------|------|
| Página antiga / empresas sumiram | `encerrar_servidor.bat` + `reiniciar.bat` |
| Nenhuma empresa elegível | Vincular certificados em **Certificados** |
| NFe bloqueada (cStat 656) | Aguardar coluna **Rota nacional** em Empresas (~90 min) |
| NFSe ADN 429 | Sistema pausa automaticamente — aguardar cooldown |
| Pouco disco | Liberar ≥ 500 MB (recomendado 2 GB) |

---

## 7. Checklist pós-distribuição (equipe)

- [ ] Pelo menos 1 colaborador piloto instalou com sucesso
- [ ] Captura de teste (1 empresa, 1 competência) concluída
- [ ] Relatório Excel gerado em `/relatorios`
- [ ] Canal de suporte definido (WhatsApp, e-mail, issue no GitHub)
- [ ] Política de atualização: `git pull` semanal ou quando houver release

---

*Central Fiscal v1.0.0 — aplicação local, um servidor por máquina.*
