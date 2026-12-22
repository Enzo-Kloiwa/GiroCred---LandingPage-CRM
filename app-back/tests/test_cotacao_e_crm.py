"""Testes do formulário público e do fluxo do CRM."""
from datetime import date, timedelta

import pytest

from app.db import AutorizacaoSCR, Lead, agora
from app import servicos
from conftest import ADMIN_PATH, ORIGEM, csrf, entrar, enviar_cotacao, montar, payload, cpf_valido


def test_cotacao_valida_recebe_protocolo(ctx):
    r = enviar_cotacao(ctx)
    assert r.status_code == 201
    assert r.json()["protocolo"].startswith("GC-")
    assert set(r.json()) == {"protocolo"}       # não devolve nenhum dado pessoal


@pytest.mark.parametrize("mudanca,campo", [
    ({"cpf": "11111111111"}, "cpf"),
    ({"cpf": "52998224700"}, "cpf"),
    ({"data_nascimento": (date.today() - timedelta(days=17 * 365)).isoformat()}, "data_nascimento"),
    ({"autorizacao_scr": False}, "autorizacao_scr"),
    ({"declaracao_titular": False}, "declaracao_titular"),
    ({"autorizacao_scr": "true"}, "autorizacao_scr"),
    ({"celular": "1132345678"}, "celular"),
    ({"email": "sem-arroba"}, "email"),
    ({"faixa_renda": "1000000"}, "faixa_renda"),
    ({"valor": "3000"}, "valor"),
    ({"valor": 0}, "valor"),
    ({"nome": "Ana"}, "nome"),
    ({"website": "http://spam"}, "website"),
])
def test_cotacao_invalida(ctx, mudanca, campo):
    r = enviar_cotacao(ctx, **mudanca)
    assert r.status_code == 422
    assert campo in r.json()["campos"]
    assert "52998224725" not in r.text           # nunca ecoa o que foi enviado


def test_cotacao_exige_json_origem_e_tamanho(ctx):
    assert ctx.cliente.post("/api/cotacao", data={"a": "b"}, headers={"Origin": ORIGEM}).status_code == 415
    assert ctx.cliente.post("/api/cotacao", json=payload()).status_code == 403
    assert enviar_cotacao(ctx, origem="https://outro-site.com").status_code == 403
    grande = ctx.cliente.post("/api/cotacao", content=b'{"x":"' + b"a" * 10000 + b'"}',
                              headers={"Origin": ORIGEM, "Content-Type": "application/json"})
    assert grande.status_code == 413


def test_limite_por_cpf(ctx):
    for _ in range(3):
        assert enviar_cotacao(ctx).status_code == 201
    assert enviar_cotacao(ctx).status_code == 429


def test_cpf_usado_com_outro_email_nao_bloqueia_o_titular(ctx):
    for i in range(3):
        assert enviar_cotacao(ctx, email=f"outra{i}@exemplo.com.br").status_code == 201
    assert enviar_cotacao(ctx).status_code == 201                  # o titular, com o próprio e-mail


def test_teto_diario_so_por_cpf(tmp_path):
    ctx = montar(tmp_path, limite_cotacoes_cpf_teto_dia=5)
    for i in range(5):
        assert enviar_cotacao(ctx, email=f"pessoa{i}@exemplo.com.br").status_code == 201
    assert enviar_cotacao(ctx, email="mais.uma@exemplo.com.br").status_code == 429


def test_limite_por_ip(tmp_path):
    ctx = montar(tmp_path, limite_cotacoes_ip_hora=5)
    for i in range(5):
        assert enviar_cotacao(ctx, cpf=cpf_valido(f"{100000000 + i}")).status_code == 201
    assert enviar_cotacao(ctx, cpf=cpf_valido("123456789")).status_code == 429


def test_pipeline_completo(ctx):
    enviar_cotacao(ctx)
    enviar_cotacao(ctx, cpf=cpf_valido("987654321"), nome="João Exemplo Souza", marketing_optin=True)
    entrar(ctx)
    token = csrf(ctx)
    h = {"Origin": ORIGEM, "X-CSRF-Token": token}

    sessao = ctx.cliente.get(ADMIN_PATH + "/api/sessao").json()
    assert list(sessao["rotulos"]["status"]) == ["esperando", "em_analise", "aprovado", "contratado", "negado",
                                                 "desistiu"]

    leads = ctx.cliente.get(ADMIN_PATH + "/api/leads").json()["leads"]
    assert len(leads) == 2 and {l["status"] for l in leads} == {"esperando"}
    lead = next(l for l in leads if l["nome"] == "Maria Teste da Silva")

    det = ctx.cliente.get(f"{ADMIN_PATH}/api/leads/{lead['id']}").json()
    assert det["cpf_mascarado"] == "529.***.***-25" and det["idade"] >= 18
    assert ctx.cliente.post(f"{ADMIN_PATH}/api/leads/{lead['id']}/revelar-cpf", headers=h).json()["cpf"] == "529.982.247-25"

    assert ctx.cliente.post(f"{ADMIN_PATH}/api/leads/{lead['id']}/status", json={"status": "em_analise"}, headers=h).status_code == 200
    sem_motivo = ctx.cliente.post(f"{ADMIN_PATH}/api/leads/{lead['id']}/status", json={"status": "negado"}, headers=h)
    assert sem_motivo.status_code == 422
    outro_sem_obs = ctx.cliente.post(f"{ADMIN_PATH}/api/leads/{lead['id']}/status",
                                     json={"status": "negado", "motivo": "outro"}, headers=h)
    assert outro_sem_obs.status_code == 422
    negado = ctx.cliente.post(f"{ADMIN_PATH}/api/leads/{lead['id']}/status",
                              json={"status": "negado", "motivo": "capacidade_pagamento", "observacao": "Parcela acima de 30% da renda"},
                              headers=h).json()
    assert negado["status"] == "negado" and negado["motivo_negativa"] == "capacidade_pagamento"
    assert [x["para"] for x in negado["historico"]] == ["esperando", "em_analise", "negado"]
    assert negado["notas"][0]["texto"] == "Parcela acima de 30% da renda"

    nota = ctx.cliente.post(f"{ADMIN_PATH}/api/leads/{lead['id']}/notas", json={"texto": "Cliente pediu revisão"}, headers=h)
    assert len(nota.json()["notas"]) == 2
    revisao = ctx.cliente.post(f"{ADMIN_PATH}/api/leads/{lead['id']}/status", json={"status": "em_analise"}, headers=h)
    assert revisao.json()["motivo_negativa"] is None


def test_status_inexistente_recusado(ctx):
    enviar_cotacao(ctx)
    entrar(ctx)
    token = csrf(ctx)
    lead = ctx.cliente.get(ADMIN_PATH + "/api/leads").json()["leads"][0]
    r = ctx.cliente.post(f"{ADMIN_PATH}/api/leads/{lead['id']}/status", json={"status": "pre_aprovado"},
                         headers={"Origin": ORIGEM, "X-CSRF-Token": token})
    assert r.status_code == 422


def test_exclusao_a_pedido_do_titular_guarda_prova_do_scr(ctx):
    enviar_cotacao(ctx)
    entrar(ctx)
    token = csrf(ctx)
    h = {"Origin": ORIGEM, "X-CSRF-Token": token}
    lead = ctx.cliente.get(ADMIN_PATH + "/api/leads").json()["leads"][0]
    ctx.cliente.post(f"{ADMIN_PATH}/api/leads/{lead['id']}/scr-consultado", headers=h)
    errado = ctx.cliente.post(f"{ADMIN_PATH}/api/leads/{lead['id']}/excluir", json={"confirmacao": "GC-ERRADO"}, headers=h)
    assert errado.status_code == 422
    ok = ctx.cliente.post(f"{ADMIN_PATH}/api/leads/{lead['id']}/excluir", json={"confirmacao": lead["protocolo"]}, headers=h)
    assert ok.status_code == 204
    assert ctx.cliente.get(ADMIN_PATH + "/api/leads").json()["leads"] == []
    with ctx.app.state.fabrica() as db:
        registro = db.get(Lead, lead["id"])
        assert registro.nome_enc is None and registro.cpf_enc is None and registro.anonimizado_em is not None
        prova = db.query(AutorizacaoSCR).one()
        assert prova.protocolo == lead["protocolo"] and prova.guardar_ate > agora() + timedelta(days=5 * 365)


def test_expurgo_por_prazo(ctx):
    enviar_cotacao(ctx)
    enviar_cotacao(ctx, cpf=cpf_valido("222333444"))
    with ctx.app.state.fabrica() as db:
        velho = db.query(Lead).first()
        velho.retencao_ate = agora() - timedelta(days=1)
        db.commit()
        resultado = servicos.expurgar(db, ctx.app.state.cofre, ctx.cfg)
        db.commit()
        assert resultado["leads_anonimizados"] == 1
        assert db.query(Lead).filter(Lead.anonimizado_em.is_(None)).count() == 1


def test_landing_e_paginas_publicas(ctx):
    for rota in ["/", "/index.html", "/privacidade.html", "/termos.html", "/scr.html", "/acessibilidade.html",
                 "/assets/css/styles.css", "/assets/js/main.js", "/assets/fonts/instrument-serif-latin-400-normal.woff2",
                 "/assets/fonts/inter-tight-latin-wght-normal.woff2", "/assets/img/logo-girocred.svg"]:
        assert ctx.cliente.get(rota).status_code == 200, rota
    inicio = ctx.cliente.get("/").text
    assert 'action="/api/cotacao"' in inicio
    assert "superendividamento" in inicio            # alerta exigido por leis do PA e do TO


def test_correcao_de_dados_a_pedido_do_titular(ctx):
    enviar_cotacao(ctx)
    entrar(ctx)
    token = csrf(ctx)
    h = {"Origin": ORIGEM, "X-CSRF-Token": token}
    lead = ctx.cliente.get(ADMIN_PATH + "/api/leads").json()["leads"][0]
    url = f"{ADMIN_PATH}/api/leads/{lead['id']}/corrigir"
    assert ctx.cliente.post(url, json={"campo": "cpf", "valor": "52998224725"}, headers=h).status_code == 422
    assert ctx.cliente.post(url, json={"campo": "celular", "valor": "123"}, headers=h).status_code == 422
    ok = ctx.cliente.post(url, json={"campo": "celular", "valor": "(21) 99876-5432"}, headers=h)
    assert ok.status_code == 200 and ok.json()["celular"] == "(21) 99876-5432"
    acoes = [r["acao"] for r in ctx.cliente.get(ADMIN_PATH + "/api/auditoria").json()["registros"]]
    assert "corrigir_dados" in acoes


def _detalhe_por_nome(ctx, nome):
    leads = ctx.cliente.get(ADMIN_PATH + "/api/leads").json()["leads"]
    lead = next(l for l in leads if l["nome"] == nome)
    return ctx.cliente.get(f"{ADMIN_PATH}/api/leads/{lead['id']}").json()


def test_alertas_estaduais_para_publico_protegido(ctx):
    idoso = (date.today() - timedelta(days=70 * 365)).isoformat()
    enviar_cotacao(ctx, nome="Ana Aposentada Lima", celular="83987654321", ocupacao="aposentado")
    enviar_cotacao(ctx, nome="Beto Jovem Costa", cpf=cpf_valido("987654321"), celular="11987654321",
                   ocupacao="clt")
    enviar_cotacao(ctx, nome="Clara Idosa Reis", cpf=cpf_valido("123123123"), celular="11987654321",
                   ocupacao="clt", data_nascimento=idoso)
    entrar(ctx)

    pb = _detalhe_por_nome(ctx, "Ana Aposentada Lima")
    assert pb["uf_ddd"] == "PB" and pb["publico_protegido"] is True
    assert any("12.027/2021" in r["norma"] and "ADI 7027" in r["regra"] for r in pb["regras_estaduais"])

    jovem = _detalhe_por_nome(ctx, "Beto Jovem Costa")
    assert jovem["uf_ddd"] == "SP" and jovem["publico_protegido"] is False
    assert jovem["regras_estaduais"] == []          # sem alerta para quem não é do público protegido

    sp = _detalhe_por_nome(ctx, "Clara Idosa Reis")
    assert sp["publico_protegido"] is True
    assert [r["norma"] for r in sp["regras_estaduais"]] == ["Lei nº 17.832/2023, arts. 85 e 86"]


def test_mapa_de_ddd_cobre_todos_os_estados():
    from app import regras_estaduais as r
    assert len(r.DDD_UF) == 67
    assert set(r.DDD_UF.values()) == set(r.UF_NOME)
    assert r.uf_do_celular("61999999999") == "DF"
    assert r.uf_do_celular("20999999999") is None   # DDD inexistente
    assert r.uf_do_celular(None) is None and r.uf_do_celular("") is None
    assert set(r.REGRAS) <= set(r.UF_NOME)


def test_css_e_js_sao_conferidos_a_cada_visita(ctx):
    """Página nova com estilo velho (CSS guardado por 1 hora) deixava o site quebrado depois de cada mudança."""
    for caminho in ("/assets/css/styles.css", "/assets/js/main.js", "/assets/img/logo-girocred.svg", "/index.html"):
        r = ctx.cliente.get(caminho)
        assert r.status_code == 200 and r.headers["cache-control"] == "no-cache", caminho
        assert r.headers.get("etag") or r.headers.get("last-modified")
        # Se nada mudou, o navegador recebe só um "304" (sem baixar de novo).
        if r.headers.get("etag"):
            assert ctx.cliente.get(caminho, headers={"If-None-Match": r.headers["etag"]}).status_code == 304
    fonte = ctx.cliente.get("/assets/fonts/inter-tight-latin-wght-normal.woff2")
    assert fonte.headers["cache-control"] == "public, max-age=31536000, immutable"

