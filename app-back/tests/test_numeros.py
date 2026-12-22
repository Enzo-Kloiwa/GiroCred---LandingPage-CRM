"""Visitas anônimas, indicadores, relatórios, aba Contatos e aviso de pedido novo por e-mail."""
from datetime import date, timedelta

from app import estatisticas, servicos
from app.db import Lead, SalVisita, VisitaDia, VisitanteDia, agora
from conftest import ADMIN_PATH, ORIGEM, cpf_valido, csrf, entrar, enviar_cotacao, montar

NAVEGADOR = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0 Safari/537.36"


def _visitas(ctx):
    with ctx.app.state.fabrica() as db:
        linha = db.get(VisitaDia, estatisticas.hoje_local())
        return (linha.visitantes, linha.visualizacoes) if linha else (0, 0)


def test_visitas_contam_pessoas_uma_vez_por_dia_e_ignoram_robos(ctx):
    pessoa = {"User-Agent": NAVEGADOR, "Sec-Fetch-Mode": "navigate"}
    ctx.cliente.get("/", headers=pessoa)
    ctx.cliente.get("/privacidade.html", headers=pessoa)
    assert _visitas(ctx) == (1, 2)
    ctx.cliente.get("/", headers={"User-Agent": NAVEGADOR.replace("131", "130")})    # outro navegador
    assert _visitas(ctx) == (2, 3)
    for robo in ("Googlebot/2.1 (+http://www.google.com/bot.html)", "WhatsApp/2.23.20.0 A",
                 "python-requests/2.32.3 qualquer coisa aqui", "curl/8.5.0"):
        ctx.cliente.get("/", headers={"User-Agent": robo})
    ctx.cliente.get("/", headers={**pessoa, "Sec-Purpose": "prefetch"})
    ctx.cliente.get("/assets/css/styles.css", headers=pessoa)          # arquivos não contam
    ctx.cliente.head("/", headers=pessoa)
    assert _visitas(ctx) == (2, 3)


def test_marca_do_visitante_some_no_dia_seguinte(ctx):
    ctx.cliente.get("/", headers={"User-Agent": NAVEGADOR})
    amanha = agora() + timedelta(days=1)
    with ctx.app.state.fabrica() as db:
        estatisticas.apagar_marcas_antigas(db, amanha)
        db.commit()
        assert db.query(SalVisita).count() == 0 and db.query(VisitanteDia).count() == 0
        assert db.query(VisitaDia).count() == 1                       # o total fica


def test_indicadores(ctx):
    enviar_cotacao(ctx, valor=2000)
    enviar_cotacao(ctx, cpf=cpf_valido("987654321"), valor=4000)
    ctx.cliente.get("/", headers={"User-Agent": NAVEGADOR})
    entrar(ctx)
    h = {"Origin": ORIGEM, "X-CSRF-Token": csrf(ctx)}
    leads = ctx.cliente.get(ADMIN_PATH + "/api/leads").json()["leads"]
    url = f"{ADMIN_PATH}/api/leads/{leads[0]['id']}/status"
    ctx.cliente.post(url, json={"status": "aprovado"}, headers=h)
    ctx.cliente.post(url, json={"status": "em_analise"}, headers=h)
    ctx.cliente.post(url, json={"status": "aprovado"}, headers=h)       # aprovado duas vezes: conta uma
    url2 = f"{ADMIN_PATH}/api/leads/{leads[1]['id']}/status"
    ctx.cliente.post(url2, json={"status": "desistiu", "motivo": "nao_precisa"}, headers=h)

    r = ctx.cliente.get(ADMIN_PATH + "/api/indicadores?dias=7").json()
    assert len(r["serie"]) == 7 and r["ate"] == estatisticas.hoje_local().isoformat()
    t = r["totais"]
    assert t["pedidos"] == 2 and t["valor_medio"] == 3000 and t["aprovados"] == 1 and t["desistencias"] == 1
    assert t["visitantes"] == 1 and t["conversao"] == 200.0
    assert r["agora"]["aprovado"] == 1 and r["agora"]["desistiu"] == 1
    assert r["anterior"]["pedidos"] == 0 and len(r["serie_anterior"]) == 7
    assert r["serie"][-1]["pedidos"] == 2 and r["serie"][-1]["valor_medio"] == 3000
    for errado in ("dias=5", "dias=abc", "dias=", "de=2026-01-01", "de=ontem&ate=hoje"):
        resp = ctx.cliente.get(ADMIN_PATH + "/api/indicadores?" + errado)
        assert resp.status_code == 422                              # nunca 404 (o CRM sairia da sessão)


def test_indicadores_por_datas_escolhidas_ate_2_anos(ctx):
    enviar_cotacao(ctx, valor=800, parcelas=6)
    enviar_cotacao(ctx, cpf=cpf_valido("987654321"), valor=12000, parcelas=36, faixa_renda="5001-10000",
                   ocupacao="clt")
    enviar_cotacao(ctx, cpf=cpf_valido("123123123"), valor=4000, parcelas=12)
    with ctx.app.state.fabrica() as db:                    # um pedido de 1 ano e meio atrás
        enviar_cotacao(ctx, cpf=cpf_valido("321321321"), valor=2500)
        antigo = db.query(Lead).order_by(Lead.criado_em.desc()).first()
        antigo.criado_em = agora() - timedelta(days=540)
        db.commit()
    entrar(ctx)
    h = {"Origin": ORIGEM, "X-CSRF-Token": csrf(ctx)}
    ids = {l["valor"]: l["id"] for l in ctx.cliente.get(ADMIN_PATH + "/api/leads").json()["leads"]}
    url = lambda v: f"{ADMIN_PATH}/api/leads/{ids[v]}/status"
    ctx.cliente.post(url(12000), json={"status": "em_analise"}, headers=h)
    ctx.cliente.post(url(12000), json={"status": "aprovado"}, headers=h)
    ctx.cliente.post(url(12000), json={"status": "contratado"}, headers=h)
    ctx.cliente.post(url(4000), json={"status": "negado", "motivo": "capacidade_pagamento"}, headers=h)

    hoje = estatisticas.hoje_local()
    de = (hoje - timedelta(days=89)).isoformat()
    r = ctx.cliente.get(f"{ADMIN_PATH}/api/indicadores?de={de}&ate={hoje.isoformat()}")
    assert r.status_code == 200
    d = r.json()
    assert d["dias"] == 90 and len(d["serie"]) == 90 and len(d["serie_anterior"]) == 90
    assert d["anterior_ate"] == (hoje - timedelta(days=90)).isoformat()
    t = d["totais"]
    assert t["pedidos"] == 3 and t["contratados"] == 1 and t["valor_contratado"] == 12000 and t["negados"] == 1
    funil = {e["etapa"]: e["quantidade"] for e in d["funil"]}
    assert funil == {"pedidos": 3, "analisados": 2, "aprovados": 1, "contratados": 1}
    situacao = {e["codigo"]: e["quantidade"] for e in d["situacao"]}
    assert situacao["contratado"] == 1 and situacao["negado"] == 1 and situacao["esperando"] == 1
    assert [e["codigo"] for e in d["por_faixa_renda"]][0] == "ate-1500"          # ordem fixa, com zeros
    valores = {e["codigo"]: e["quantidade"] for e in d["por_valor"]}
    assert valores["ate-1000"] == 1 and valores["10001-50000"] == 1 and valores["3001-5000"] == 1
    assert {e["codigo"]: e["quantidade"] for e in d["por_parcelas"]}["25-48"] == 1
    assert d["por_origem"][0] == {"codigo": "site", "rotulo": "Direto pelo site", "quantidade": 3}
    assert sum(map(sum, d["horarios"]["contagem"])) == 3 and len(d["horarios"]["contagem"]) == 7
    assert d["tempos"]["contrato"]["pedidos"] == 1 and d["tempos"]["decisao"]["pedidos"] == 2
    assert d["motivos_negativa"][0]["codigo"] == "capacidade_pagamento"
    texto = r.text
    for pessoal in ("Maria", "52998224725", "maria@exemplo", "98765"):
        assert pessoal not in texto                                      # só números, nunca pessoas

    # O pedido antigo aparece quando o período chega até ele (até 2 anos para trás).
    de_antigo = (hoje - timedelta(days=700)).isoformat()
    ate_antigo = (hoje - timedelta(days=400)).isoformat()
    velho = ctx.cliente.get(f"{ADMIN_PATH}/api/indicadores?de={de_antigo}&ate={ate_antigo}").json()
    assert velho["totais"]["pedidos"] == 1 and velho["por_valor"][1]["quantidade"] == 1

    for consulta in (f"de={(hoje - timedelta(days=731)).isoformat()}&ate={hoje.isoformat()}",   # mais de 2 anos atrás
                     f"de={hoje.isoformat()}&ate={(hoje - timedelta(days=1)).isoformat()}",        # invertido
                     f"de={hoje.isoformat()}&ate={(hoje + timedelta(days=5)).isoformat()}"):       # futuro
        resp = ctx.cliente.get(f"{ADMIN_PATH}/api/indicadores?{consulta}")
        assert resp.status_code == 422, consulta
    assert ctx.cliente.get(f"{ADMIN_PATH}/api/indicadores?dias=365").status_code == 200


def test_relatorio_por_periodo_sem_dados_pessoais(ctx):
    enviar_cotacao(ctx, valor=5000)
    with ctx.app.state.fabrica() as db:                            # um pedido antigo, fora do período
        enviar_cotacao(ctx, cpf=cpf_valido("987654321"), nome="Pedro Antigo Ramos")
        antigo = db.query(Lead).order_by(Lead.criado_em.desc()).first()
        antigo.criado_em = agora() - timedelta(days=40)
        db.commit()
    entrar(ctx)
    hoje = estatisticas.hoje_local()
    de = (hoje - timedelta(days=6)).isoformat()
    r = ctx.cliente.get(f"{ADMIN_PATH}/api/relatorio?de={de}&ate={hoje.isoformat()}")
    assert r.status_code == 200
    rel = r.json()
    assert rel["totais"]["pedidos"] == 1 and len(rel["pedidos"]) == 1
    assert rel["pedidos"][0]["valor"] == 5000 and rel["gerado_por"] == "enzo.admin"
    texto = r.text
    for pessoal in ("Maria", "Pedro", "52998224725", "529.982", "maria@exemplo", "98765"):
        assert pessoal not in texto
    assert rel["por_ocupacao"][0]["codigo"] == "autonomo"

    for consulta in (f"de={hoje.isoformat()}&ate={de}", "de=2026-01-01", "de=ontem&ate=hoje", "dias=30",
                     "de=2019-01-01&ate=2019-01-02", f"de={(hoje - timedelta(days=800)).isoformat()}&ate={hoje.isoformat()}"):
        assert ctx.cliente.get(f"{ADMIN_PATH}/api/relatorio?{consulta}").status_code == 422, consulta
    # Até 2 anos de uma vez.
    dois_anos = ctx.cliente.get(f"{ADMIN_PATH}/api/relatorio?de={(hoje - timedelta(days=730)).isoformat()}&ate={hoje.isoformat()}")
    assert dois_anos.status_code == 200 and dois_anos.json()["totais"]["pedidos"] == 2
    acoes = [x["acao"] for x in ctx.cliente.get(ADMIN_PATH + "/api/auditoria").json()["registros"]]
    assert "gerar_relatorio" in acoes


def test_auditoria_por_periodo(ctx):
    entrar(ctx)
    hoje = estatisticas.hoje_local()
    r = ctx.cliente.get(f"{ADMIN_PATH}/api/auditoria?de={hoje.isoformat()}&ate={hoje.isoformat()}")
    assert r.status_code == 200
    d = r.json()
    assert d["periodo"] == {"de": hoje.isoformat(), "ate": hoje.isoformat()} and d["registros"]
    ontem = (hoje - timedelta(days=1)).isoformat()
    vazio = ctx.cliente.get(f"{ADMIN_PATH}/api/auditoria?de={ontem}&ate={ontem}").json()
    assert vazio["registros"] == [] and vazio["mais"] is False
    assert ctx.cliente.get(f"{ADMIN_PATH}/api/auditoria?de={ontem}").status_code == 422
    assert ctx.cliente.get(f"{ADMIN_PATH}/api/auditoria").json()["periodo"] is None


def test_contatos_em_ordem_de_prioridade(ctx):
    enviar_cotacao(ctx, nome="Ana Nova Lima")
    enviar_cotacao(ctx, nome="Bruno Velho Dias", cpf=cpf_valido("987654321"))
    enviar_cotacao(ctx, nome="Carla Ofertas Reis", cpf=cpf_valido("123123123"), marketing_optin=True)
    enviar_cotacao(ctx, nome="Davi Sem Ofertas", cpf=cpf_valido("321321321"))
    entrar(ctx)
    h = {"Origin": ORIGEM, "X-CSRF-Token": csrf(ctx)}
    ids = {l["nome"]: l["id"] for l in ctx.cliente.get(ADMIN_PATH + "/api/leads").json()["leads"]}
    with ctx.app.state.fabrica() as db:
        velho = db.get(Lead, ids["Bruno Velho Dias"])
        velho.status_desde = velho.criado_em = agora() - timedelta(hours=30)
        db.commit()
    for nome in ("Carla Ofertas Reis", "Davi Sem Ofertas"):
        ctx.cliente.post(f"{ADMIN_PATH}/api/leads/{ids[nome]}/status",
                         json={"status": "negado", "motivo": "fora_politica"}, headers=h)

    contatos = ctx.cliente.get(ADMIN_PATH + "/api/contatos").json()["contatos"]
    ordem = [(c["nome"], c["prioridade"]) for c in contatos]
    assert ordem == [("Bruno Velho Dias", "urgente"), ("Ana Nova Lima", "alta"),
                     ("Carla Ofertas Reis", "futuro"), ("Davi Sem Ofertas", "sem_ofertas")]
    assert contatos[0]["celular"] == "(11) 98765-4321" and contatos[0]["criado_em"]
    acoes = [x["acao"] for x in ctx.cliente.get(ADMIN_PATH + "/api/auditoria").json()["registros"]]
    assert "listar_contatos" in acoes


def test_prioridade_regras():
    from types import SimpleNamespace
    agora_ = agora()

    def lead(status, horas=1, optin=False, vence_em_dias=100):
        return SimpleNamespace(status=status, status_desde=agora_ - timedelta(hours=horas), marketing_optin=optin,
                               retencao_ate=agora_ + timedelta(days=vence_em_dias))
    assert servicos.prioridade(lead("esperando"), agora_)[0] == "alta"
    assert servicos.prioridade(lead("esperando", horas=25), agora_)[0] == "urgente"
    assert servicos.prioridade(lead("em_analise", vence_em_dias=3), agora_)[0] == "urgente"
    assert servicos.prioridade(lead("aprovado"), agora_)[0] == "alta"
    assert servicos.prioridade(lead("aprovado", horas=80), agora_)[0] == "urgente"
    assert servicos.prioridade(lead("em_analise"), agora_)[0] == "media"
    assert servicos.prioridade(lead("contratado"), agora_)[0] == "cliente"
    assert servicos.prioridade(lead("desistiu", optin=True), agora_)[0] == "futuro"
    assert servicos.prioridade(lead("negado", vence_em_dias=1), agora_)[0] == "sem_ofertas"


def test_aviso_de_pedido_novo_por_email_sem_dados_pessoais(tmp_path):
    ctx = montar(tmp_path, emails_notificacao=("equipe@girocred.com.br",))
    enviar_cotacao(ctx, valor=12500, parcelas=18)
    msg = ctx.app.state.correio.caixa[-1]
    assert msg["To"] == "equipe@girocred.com.br"
    texto = msg.get_content() + msg["Subject"]
    assert "R$ 12.500" in texto and "18" in texto and "GC-" in texto
    for pessoal in ("Maria", "52998224725", "maria@exemplo", "98765", ADMIN_PATH):
        assert pessoal not in texto


def test_sem_destinatario_nao_envia(ctx):
    enviar_cotacao(ctx)
    assert ctx.app.state.correio.caixa == []


def test_sessao_informa_situacao_do_email(ctx):
    entrar(ctx)
    email = ctx.cliente.get(ADMIN_PATH + "/api/sessao").json()["email"]
    assert email == {"modo": "memoria", "ativo": True, "avisos_para": []}


def test_numeros_agrupam_pelo_dia_de_brasilia(ctx):
    enviar_cotacao(ctx)
    with ctx.app.state.fabrica() as db:
        lead = db.query(Lead).one()
        # 01h30 de 10/03 em UTC = 22h30 de 09/03 em Brasília
        from datetime import datetime, timezone
        lead.criado_em = datetime(2026, 3, 10, 1, 30, tzinfo=timezone.utc)
        db.commit()
        n = estatisticas.numeros(db, date(2026, 3, 9), date(2026, 3, 10))
    assert [d["pedidos"] for d in n["serie"]] == [1, 0]
