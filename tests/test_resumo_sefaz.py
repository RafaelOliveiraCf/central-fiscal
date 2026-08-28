"""Testes para resumo SEFAZ na captura."""

from app.models.empresa import Empresa
from app.services.captura.resumo_sefaz import (
    ConsultaSefazResumo,
    formatar_resumo_sefaz,
    montar_dicas_sem_documentos,
)


def _empresa(**kwargs) -> Empresa:
    base = {
        "id": 1,
        "razao_social": "Empresa Teste",
        "cnpj": "33589784000194",
        "uf": "SC",
        "certificado_status": "nao_encontrado",
    }
    base.update(kwargs)
    return Empresa(**base)


def test_formatar_resumo_sefaz_inclui_cstat():
    resumos = [
        ConsultaSefazResumo(
            rota="SC NFC-e (emitidas)",
            cstat="117",
            motivo="Nenhum documento localizado",
            docs_retornados=0,
            ult_nsu="000000000000000",
        )
    ]
    texto = formatar_resumo_sefaz(resumos)
    assert "117" in texto
    assert "SC NFC-e" in texto


def test_montar_dicas_sem_documentos_sc_sem_certificado():
    empresa = _empresa()
    dicas = montar_dicas_sem_documentos(
        empresa,
        ["nfe_sc"],
        "08/2026",
        [
            ConsultaSefazResumo(
                rota="SC NFe (recebidas)",
                cstat="117",
                motivo="",
                docs_retornados=0,
                ult_nsu="0",
            )
        ],
    )
    assert "Nenhum documento novo encontrado" in dicas
    assert "NFSe" in dicas or "contador" in dicas
