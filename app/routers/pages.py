from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from sqlalchemy.orm import Session
from datetime import datetime
from urllib.parse import quote

from app.config import RUNTIME_MODE
from app.database import get_db
from app.models.empresa import Empresa, STATUS_CERTIFICADO_VALIDO, STATUS_SEM_CERTIFICADO
from app.services.auth.scope import empresas_query, obter_empresa
from app.services.certificados.display import (
    contar_certificados_vencidos,
    preparar_certificados_exibicao,
)
from app.services.certificados.windows import (
    invalidar_cache_certificados,
    listar_certificados,
    marcar_como_contador,
    desmarcar_contador,
    obter_certificados_contador,
    vincular_certificados_empresas,
)
from app.services.empresas.contador import (
    definir_contador_empresas,
    rotulo_contador_empresa,
)
from app.services.empresas.gerenciar import excluir_empresa as remover_empresa
from app.services.empresas.gerenciar import excluir_empresas
from app.services.empresas.lote import (
    atualizar_cadastro_todas_empresas,
    gerar_modelo_excel,
    importar_empresas_lote,
    importar_panambi_pos_cadastro,
    salvar_empresa_por_cnpj,
)
from app.services.configuracao.panambi import (
    obter_configuracao_panambi,
    panambi_configurado,
    salvar_credenciais_panambi,
)
from app.services.dashboard.empresa_analytics import listar_empresas_dashboard
from app.services.dashboard.resumo import montar_resumo_dashboard
from app.services.captura.engine import engine
from app.services.empresas.captura import listar_empresas_elegiveis
from app.models.captura import TipoDocumento
from app.templating import render_template, templates
from app.utils.formatadores import extrair_nome_certificado

router = APIRouter()


@router.get("/", response_class=HTMLResponse)
async def dashboard(request: Request, db: Session = Depends(get_db)):
    ctx = montar_resumo_dashboard(db)
    ctx["request"] = request
    return templates.TemplateResponse("dashboard.html", ctx)


@router.get("/empresas", response_class=HTMLResponse)
async def listar_empresas(
    request: Request,
    db: Session = Depends(get_db),
    q: str = "",
    msg: str = "",
    erro: str = "",
):
    try:
        empresas = empresas_query(db).order_by(Empresa.razao_social).all()
        contadores = obter_certificados_contador(db)
        contador_opcoes = [
            {"thumbprint": c.thumbprint, "nome": extrair_nome_certificado(c.subject)}
            for c in contadores
        ]
        contador_por_id = {
            e.id: rotulo_contador_empresa(db, e)
            for e in empresas
        }

        return templates.TemplateResponse(
            "empresas/lista.html",
            {
                "request": request,
                "empresas": empresas,
                "contador_por_id": contador_por_id,
                "contador_opcoes": contador_opcoes,
                "busca": q,
                "msg": msg,
                "erro": erro,
            },
        )
    except Exception as exc:
        import logging
        logging.getLogger(__name__).exception("Erro ao listar empresas")
        return templates.TemplateResponse(
            "empresas/lista.html",
            {
                "request": request,
                "empresas": [],
                "contador_por_id": {},
                "contador_opcoes": [],
                "busca": q,
                "msg": msg,
                "erro": f"Erro ao carregar empresas: {exc}",
            },
        )


@router.get("/empresas/nova", response_class=HTMLResponse)
async def nova_empresa_form(request: Request):
    return templates.TemplateResponse(
        "empresas/form.html",
        {"request": request, "empresa": None, "erro": None},
    )


@router.post("/empresas/nova")
async def cadastrar_empresa(
    request: Request,
    cnpj: str = Form(...),
    db: Session = Depends(get_db),
):
    try:
        empresa, status, mensagem = await salvar_empresa_por_cnpj(
            db, cnpj, atualizar_existente=False
        )

        if status == "erro":
            return templates.TemplateResponse(
                "empresas/form.html",
                {"request": request, "empresa": None, "erro": mensagem},
                status_code=400,
            )

        if status == "existente" and mensagem == "Já cadastrada":
            return templates.TemplateResponse(
                "empresas/form.html",
                {
                    "request": request,
                    "empresa": None,
                    "erro": f"Empresa com CNPJ {empresa.cnpj_formatado} já está cadastrada.",
                },
                status_code=400,
            )

        return RedirectResponse(url=f"/empresas/{empresa.id}", status_code=303)

    except Exception:
        db.rollback()
        return templates.TemplateResponse(
            "empresas/form.html",
            {
                "request": request,
                "empresa": None,
                "erro": "Erro ao salvar a empresa. Verifique o CNPJ e tente novamente.",
            },
            status_code=500,
        )


@router.get("/empresas/lote", response_class=HTMLResponse)
async def importar_lote_form(request: Request):
    return templates.TemplateResponse(
        "empresas/lote_form.html",
        {"request": request, "erro": None},
    )


@router.get("/empresas/lote/modelo")
async def baixar_modelo_excel():
    conteudo = gerar_modelo_excel()
    return Response(
        content=conteudo,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": 'attachment; filename="modelo_empresas.xlsx"'},
    )


@router.post("/empresas/lote", response_class=HTMLResponse)
async def importar_lote(
    request: Request,
    arquivo: UploadFile = File(...),
    db: Session = Depends(get_db),
):
    if not arquivo.filename or not arquivo.filename.lower().endswith((".xlsx", ".xls")):
        return templates.TemplateResponse(
            "empresas/lote_form.html",
            {"request": request, "erro": "Envie um arquivo Excel (.xlsx)."},
            status_code=400,
        )

    conteudo = await arquivo.read()
    if not conteudo:
        return templates.TemplateResponse(
            "empresas/lote_form.html",
            {"request": request, "erro": "Arquivo vazio."},
            status_code=400,
        )

    try:
        resultado = await importar_empresas_lote(db, conteudo)
    except ValueError as e:
        return templates.TemplateResponse(
            "empresas/lote_form.html",
            {"request": request, "erro": str(e)},
            status_code=400,
        )
    except Exception:
        return templates.TemplateResponse(
            "empresas/lote_form.html",
            {
                "request": request,
                "erro": "Erro ao processar o arquivo. Verifique o formato e tente novamente.",
            },
            status_code=500,
        )

    return templates.TemplateResponse(
        "empresas/lote_resultado.html",
        {"request": request, "resultado": resultado, "panambi_msg": None, "panambi_erro": None},
    )


@router.post("/empresas/lote/panambi", response_class=HTMLResponse)
async def importar_panambi_apos_lote(
    request: Request,
    arquivo_panambi: UploadFile = File(...),
    db: Session = Depends(get_db),
):
    """Vincula cadastros econômicos Panambi a empresas já cadastradas."""
    if not arquivo_panambi.filename or not arquivo_panambi.filename.lower().endswith(".xlsx"):
        return templates.TemplateResponse(
            "empresas/lote_resultado.html",
            {
                "request": request,
                "resultado": None,
                "panambi_erro": "Envie o Relatorio.xlsx da prefeitura (.xlsx).",
                "panambi_msg": None,
            },
            status_code=400,
        )

    conteudo = await arquivo_panambi.read()
    try:
        panambi = importar_panambi_pos_cadastro(db, conteudo)
    except ValueError as exc:
        return templates.TemplateResponse(
            "empresas/lote_resultado.html",
            {
                "request": request,
                "resultado": None,
                "panambi_erro": str(exc),
                "panambi_msg": None,
            },
            status_code=400,
        )

    msg = (
        f"Carteira Panambi: {panambi.vinculados} vinculado(s), "
        f"{panambi.atualizados} atualizado(s), "
        f"{panambi.sem_vinculo} sem vínculo, "
        f"{panambi.ambiguos} ambíguo(s)."
    )
    return templates.TemplateResponse(
        "empresas/lote_panambi_resultado.html",
        {"request": request, "panambi": panambi, "mensagem": msg},
    )


@router.post("/empresas/excluir")
async def excluir_empresas_lote(
    empresa_ids: list[int] = Form(default=[]),
    db: Session = Depends(get_db),
):
    removidas = excluir_empresas(db, empresa_ids)
    if removidas == 0:
        return RedirectResponse(
            url=f"/empresas?msg={quote('Nenhuma empresa selecionada para remoção.')}",
            status_code=303,
        )
    if removidas == 1:
        msg = "1 empresa removida com sucesso."
    else:
        msg = f"{removidas} empresas removidas com sucesso."
    return RedirectResponse(url=f"/empresas?msg={quote(msg)}", status_code=303)


@router.post("/empresas/atualizar-cadastro")
async def atualizar_cadastro_todas(db: Session = Depends(get_db)):
    resultado = await atualizar_cadastro_todas_empresas(db)

    if resultado.total == 0:
        return RedirectResponse(
            url=f"/empresas?msg={quote('Nenhuma empresa cadastrada para atualizar.')}",
            status_code=303,
        )

    if resultado.erros:
        detalhes = "; ".join(resultado.mensagens_erro)
        msg = (
            f"{resultado.atualizadas} de {resultado.total} empresa(s) atualizada(s). "
            f"{resultado.erros} erro(s)."
        )
        if detalhes:
            msg = f"{msg} {detalhes}"
        return RedirectResponse(url=f"/empresas?erro={quote(msg)}", status_code=303)

    return RedirectResponse(
        url=f"/empresas?msg={quote(f'Cadastro de {resultado.atualizadas} empresa(s) atualizado com sucesso.')}",
        status_code=303,
    )


@router.get("/empresas/{empresa_id}", response_class=HTMLResponse)
async def detalhe_empresa(
    request: Request,
    empresa_id: int,
    db: Session = Depends(get_db),
    msg: str = "",
    erro: str = "",
):
    empresa = obter_empresa(db, empresa_id)
    if not empresa:
        raise HTTPException(status_code=404, detail="Empresa não encontrada")

    try:
        contadores = obter_certificados_contador(db)
        contador_opcoes = [
            {"thumbprint": c.thumbprint, "nome": extrair_nome_certificado(c.subject)}
            for c in contadores
        ]
        contador_label = rotulo_contador_empresa(db, empresa)
    except Exception as exc:
        contador_opcoes = []
        contador_label = "—"
        erro = erro or f"Não foi possível carregar certificados do contador: {exc}"

    return render_template(
        request,
        "empresas/detalhe.html",
        {
            "empresa": empresa,
            "contador_opcoes": contador_opcoes,
            "contador_label": contador_label,
            "msg": msg,
            "erro": erro,
        },
    )


@router.post("/empresas/{empresa_id}/contador")
async def definir_contador_empresa(
    empresa_id: int,
    contador_thumbprint: str = Form(""),
    db: Session = Depends(get_db),
):
    thumbprint = contador_thumbprint.strip() or None
    _, mensagem = definir_contador_empresas(db, [empresa_id], thumbprint)
    return RedirectResponse(
        url=f"/empresas/{empresa_id}?msg={quote(mensagem)}",
        status_code=303,
    )


@router.post("/empresas/contador-lote")
async def definir_contador_lote(
    empresa_ids: list[int] = Form(...),
    contador_thumbprint: str = Form(""),
    db: Session = Depends(get_db),
):
    thumbprint = contador_thumbprint.strip() or None
    _, mensagem = definir_contador_empresas(db, empresa_ids, thumbprint)
    return RedirectResponse(url=f"/empresas?msg={quote(mensagem)}", status_code=303)


@router.post("/empresas/{empresa_id}/atualizar-cadastro")
async def atualizar_cadastro_empresa(empresa_id: int, db: Session = Depends(get_db)):
    empresa = obter_empresa(db, empresa_id)
    if not empresa:
        return RedirectResponse(
            url=f"/empresas?msg={quote('Empresa não encontrada.')}",
            status_code=303,
        )

    _, status, mensagem = await salvar_empresa_por_cnpj(
        db, empresa.cnpj, atualizar_existente=True
    )
    if status == "erro":
        return RedirectResponse(
            url=f"/empresas/{empresa_id}?erro={quote(mensagem)}",
            status_code=303,
        )

    return RedirectResponse(
        url=f"/empresas/{empresa_id}?msg={quote('Cadastro atualizado com sucesso.')}",
        status_code=303,
    )


@router.post("/empresas/{empresa_id}/excluir")
async def excluir_empresa(empresa_id: int, db: Session = Depends(get_db)):
    if remover_empresa(db, empresa_id):
        msg = "Empresa removida com sucesso."
    else:
        msg = "Empresa não encontrada."
    return RedirectResponse(url=f"/empresas?msg={quote(msg)}", status_code=303)


@router.post("/certificados/atualizar")
async def atualizar_certificados(
    db: Session = Depends(get_db),
    empresa_id: int | None = Form(None),
):
    if RUNTIME_MODE == "cloud":
        return RedirectResponse(
            url="/certificados?erro="
            + quote("Use o botão Atualizar certificados com o conector local ativo."),
            status_code=303,
        )

    invalidar_cache_certificados()
    vincular_certificados_empresas(db, force_refresh=True)

    if empresa_id is not None:
        empresa = obter_empresa(db, empresa_id)
        if empresa:
            return RedirectResponse(
                url=f"/empresas/{empresa_id}?msg={quote('Vínculo de certificado atualizado.')}",
                status_code=303,
            )

    return RedirectResponse(url="/certificados?todos=1", status_code=303)


@router.get("/certificados", response_class=HTMLResponse)
async def pagina_certificados(
    request: Request,
    db: Session = Depends(get_db),
    todos: bool = True,
    msg: str = "",
    erro: str = "",
):
    panambi = obter_configuracao_panambi(db)
    empresas = empresas_query(db).order_by(Empresa.razao_social).all()

    if RUNTIME_MODE == "cloud":
        return render_template(
            request,
            "certificados.html",
            {
                "certificados": [],
                "stats": {"vinculados": 0, "nao_encontrados": 0, "vencidos": 0},
                "contadores": [],
                "panambi": panambi,
                "panambi_ok": panambi_configurado(db),
                "total_windows": 0,
                "mostrar_todos": todos,
                "msg": msg,
                "erro": erro,
                "empresas": empresas,
                "cloud_loading": True,
            },
        )

    stats = vincular_certificados_empresas(db)
    certs = listar_certificados()
    stats["vencidos"] = contar_certificados_vencidos(certs)
    certificados = preparar_certificados_exibicao(certs, db, mostrar_todos=todos)
    contadores = obter_certificados_contador(db)

    return render_template(
        request,
        "certificados.html",
        {
            "certificados": certificados,
            "stats": stats,
            "contadores": contadores,
            "panambi": panambi,
            "panambi_ok": panambi_configurado(db),
            "total_windows": len(certs),
            "mostrar_todos": todos,
            "msg": msg,
            "erro": erro,
            "empresas": empresas,
            "cloud_loading": False,
        },
    )


@router.post("/certificados/{thumbprint}/marcar-contador")
async def toggle_marcar_contador(thumbprint: str, db: Session = Depends(get_db)):
    if RUNTIME_MODE == "cloud":
        return RedirectResponse(
            url="/certificados?erro="
            + quote("Use o botão Marcar contador na tabela com o conector local ativo."),
            status_code=303,
        )
    ok, mensagem = marcar_como_contador(db, thumbprint)
    param = "msg" if ok else "erro"
    url = f"/certificados?todos=1&{param}={quote(mensagem)}"
    if ok:
        url += "#panambi"
    return RedirectResponse(url=url, status_code=303)


@router.post("/certificados/{thumbprint}/desmarcar-contador")
async def toggle_desmarcar_contador(thumbprint: str, db: Session = Depends(get_db)):
    if RUNTIME_MODE == "cloud":
        return RedirectResponse(
            url="/certificados?erro="
            + quote("Use o botão Desmarcar na tabela com o conector local ativo."),
            status_code=303,
        )
    ok, mensagem = desmarcar_contador(db, thumbprint)
    param = "msg" if ok else "erro"
    return RedirectResponse(url=f"/certificados?todos=1&{param}={quote(mensagem)}", status_code=303)


@router.post("/certificados/panambi")
async def salvar_panambi(
    db: Session = Depends(get_db),
    panambi_username: str = Form(""),
    panambi_password: str = Form(""),
    panambi_cadastro: str = Form(""),
    panambi_serie: str = Form("1"),
):
    if RUNTIME_MODE == "cloud":
        return RedirectResponse(
            url="/certificados?erro="
            + quote("Configure o Panambi pelo modal na página com o conector local ativo."),
            status_code=303,
        )
    contadores = obter_certificados_contador(db)
    if not contadores:
        return RedirectResponse(
            url="/certificados?erro="
            + quote("Marque um certificado como contador antes de configurar o Panambi."),
            status_code=303,
        )
    if not panambi_username.strip():
        return RedirectResponse(
            url="/certificados#panambi?erro=" + quote("Informe o usuário do Atende.Net."),
            status_code=303,
        )
    registro = obter_configuracao_panambi(db)
    if not panambi_password.strip() and not (registro and registro.password):
        return RedirectResponse(
            url="/certificados#panambi?erro=" + quote("Informe a senha do Atende.Net."),
            status_code=303,
        )
    salvar_credenciais_panambi(
        db,
        username=panambi_username,
        password=panambi_password,
        cadastro=panambi_cadastro,
        serie=panambi_serie,
    )
    return RedirectResponse(
        url="/certificados#panambi?msg=" + quote("Credenciais Panambi salvas com sucesso."),
        status_code=303,
    )


@router.get("/relatorios", response_class=HTMLResponse)
async def pagina_relatorios(request: Request, db: Session = Depends(get_db)):
    ano_atual = datetime.now().year
    return render_template(
        request,
        "relatorios.html",
        {
            "empresas": listar_empresas_dashboard(db),
            "ano_atual": ano_atual,
            "competencia_padrao": f"{datetime.now().month:02d}/{ano_atual}",
        },
    )


def _competencia_padrao() -> str:
    agora = datetime.now()
    return f"{agora.month:02d}/{agora.year}"


@router.get("/captura", response_class=HTMLResponse)
async def pagina_captura(request: Request, db: Session = Depends(get_db)):
    empresas_elegiveis = listar_empresas_elegiveis(db)
    job_ativo = None
    status_inicial = None
    if RUNTIME_MODE in ("full", "cloud"):
        job_ativo = engine.obter_job_ativo(db)
        if job_ativo:
            status_inicial = engine._status_payload(db, job_ativo.id)

    com_cert = sum(1 for e in empresas_elegiveis if e["motivo"] == "certificado")
    via_contador = sum(1 for e in empresas_elegiveis if e["motivo"] == "via_contador")

    return render_template(
        request,
        "captura.html",
        {
            "empresas_elegiveis": empresas_elegiveis,
            "total_elegiveis": len(empresas_elegiveis),
            "empresas_com_certificado": com_cert,
            "empresas_via_contador": via_contador,
            "competencia_padrao": _competencia_padrao(),
            "job_ativo": job_ativo,
            "status_inicial": status_inicial,
            "tipos": TipoDocumento,
        },
    )
