"""Funil completo: Esperando → Em análise → Aprovado → Contratado, com as saídas Negado e Desistiu."""
from datetime import timedelta

import pytest

from app.db import Lead, agora
from conftest import ADMIN_PATH, ORIGEM, csrf, entrar, enviar_cotacao


def _preparar(ctx):
    enviar_cotacao(ctx)
    entrar(ctx)
    h = {"Origin": ORIGEM, "X-CSRF-Token": csrf(ctx)}
    lead = ctx.cliente.get(ADMIN_PATH + "/api/leads").json()["leads"][0]
    url = f"{ADMIN_PATH}/api/leads/{lead['id']}/status"
    return lead, url, h


def test_caminho_feliz_ate_contratado_estende_a_guarda(ctx):
    lead, url, h = _preparar(ctx)
    for etapa in ("em_analise", "aprovado"):
        assert ctx.cliente.post(url, json={"status": etapa}, headers=h).status_code == 200
    antes = ctx.cliente.get(f"{ADMIN_PATH}/api/leads/{lead['id']}").json()["retencao_ate"]
    contratado = ctx.cliente.post(url, json={"status": "contratado"}, headers=h).json()
    assert contratado["status"] == "contratado"
    assert contratado["retencao_ate"] > antes
    with ctx.app.state.fabrica() as db:
        registro = db.get(Lead, lead["id"])
        assert registro.retencao_ate > agora() + timedelta(days=ctx.cfg.retencao_contratados_dias - 1)
    assert [x["para"] for x in contratado["historico"]] == ["esperando", "em_analise", "aprovado", "contratado"]


def test_contratar_exige_aprovacao(ctx):
    _lead, url, h = _preparar(ctx)
    r = ctx.cliente.post(url, json={"status": "contratado"}, headers=h)
    assert r.status_code == 422 and "aprove" in r.json()["erro"]
    ctx.cliente.post(url, json={"status": "em_analise"}, headers=h)
    assert ctx.cliente.post(url, json={"status": "contratado"}, headers=h).status_code == 422


def test_desistencia_exige_motivo_da_lista_certa(ctx):
    _lead, url, h = _preparar(ctx)
    assert ctx.cliente.post(url, json={"status": "desistiu"}, headers=h).status_code == 422
    # motivo de negativa não serve para desistência (e vice-versa)
    errado = ctx.cliente.post(url, json={"status": "desistiu", "motivo": "historico_credito"}, headers=h)
    assert errado.status_code == 422
    assert ctx.cliente.post(url, json={"status": "negado", "motivo": "conseguiu_outro"}, headers=h).status_code == 422
    assert ctx.cliente.post(url, json={"status": "desistiu", "motivo": "outro"}, headers=h).status_code == 422
    ok = ctx.cliente.post(url, json={"status": "desistiu", "motivo": "taxa_ou_parcela"}, headers=h).json()
    assert ok["status"] == "desistiu" and ok["motivo"] == "taxa_ou_parcela"
    assert ok["historico"][-1]["motivo"] == "taxa_ou_parcela"


def test_reabrir_e_arrependimento(ctx):
    _lead, url, h = _preparar(ctx)
    ctx.cliente.post(url, json={"status": "negado", "motivo": "fora_politica"}, headers=h)
    assert ctx.cliente.post(url, json={"status": "aprovado"}, headers=h).status_code == 422   # reabre pela análise
    reaberto = ctx.cliente.post(url, json={"status": "em_analise"}, headers=h).json()
    assert reaberto["motivo"] is None
    ctx.cliente.post(url, json={"status": "aprovado"}, headers=h)
    ctx.cliente.post(url, json={"status": "contratado"}, headers=h)
    assert ctx.cliente.post(url, json={"status": "esperando"}, headers=h).status_code == 422
    arrependeu = ctx.cliente.post(url, json={"status": "desistiu", "motivo": "arrependimento"}, headers=h).json()
    assert arrependeu["status"] == "desistiu"


@pytest.mark.parametrize("corpo", [
    {"status": "aprovado", "motivo": "fora_politica"},     # motivo só em negativa/desistência
    {"status": "negado", "motivo": "nao_existe"},
])
def test_corpos_invalidos(ctx, corpo):
    _lead, url, h = _preparar(ctx)
    assert ctx.cliente.post(url, json=corpo, headers=h).status_code == 422


def test_rotulos_trazem_transicoes_e_motivos(ctx):
    entrar(ctx)
    rotulos = ctx.cliente.get(ADMIN_PATH + "/api/sessao").json()["rotulos"]
    assert rotulos["transicoes"]["aprovado"] == ["em_analise", "contratado", "negado", "desistiu"]
    assert "contratado" not in rotulos["transicoes"]["esperando"]
    assert "arrependimento" in rotulos["motivos_desistencia"]
    assert rotulos["em_andamento"] == ["esperando", "em_analise", "aprovado"]
