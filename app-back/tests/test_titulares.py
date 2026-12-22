"""Página "Seus dados": cópia automática, parar ofertas e pedidos que viram tarefa no CRM."""
import re
from datetime import timedelta

from app.db import Lead, SolicitacaoTitular, agora
from conftest import ADMIN_PATH, ORIGEM, cpf_valido, csrf, entrar, enviar_cotacao

CPF = "52998224725"
EMAIL = "maria@exemplo.com.br"


def _pedir(ctx, **mudancas):
    corpo = {"cpf": CPF, "email": EMAIL, "tipo": "copia"}
    corpo.update(mudancas)
    return ctx.cliente.post("/api/meus-dados", json=corpo, headers={"Origin": ORIGEM})


def _link(ctx):
    texto = ctx.app.state.correio.caixa[-1].get_content()
    achado = re.search(r"/meus-dados\.html#t=([A-Za-z0-9_-]+)", texto)
    assert achado, texto
    return achado.group(1)


def _abrir(ctx, token, acao="abrir"):
    return ctx.cliente.post(f"/api/meus-dados/{acao}", json={"token": token}, headers={"Origin": ORIGEM})


def test_copia_dos_dados_por_link(ctx):
    enviar_cotacao(ctx, marketing_optin=True)
    caixa = ctx.app.state.correio.caixa
    caixa.clear()
    r = _pedir(ctx, email=EMAIL.upper())
    assert r.status_code == 202 and r.json() == {"ok": True}
    assert caixa[-1]["To"] == EMAIL
    texto = caixa[-1].get_content()
    assert CPF not in texto and "Maria" not in texto           # o e-mail só leva o link
    token = _link(ctx)

    copia = _abrir(ctx, token).json()
    assert copia["tipo"] == "copia"
    pedido = copia["dados"]["pedidos"][0]
    assert pedido["nome"] == "Maria Teste da Silva" and pedido["cpf"] == "529.982.247-25"
    assert pedido["etapa_atual"] == "Esperando" and pedido["aceita_ofertas"] is True
    assert "observacao" in copia["dados"]

    with ctx.app.state.fabrica() as db:
        sol = db.query(SolicitacaoTitular).one()
        assert sol.estado == "concluida" and sol.confere is True and sol.token_hash != token

    for _ in range(4):
        assert _abrir(ctx, token).status_code == 200
    assert _abrir(ctx, token).status_code == 410            # no máximo 5 aberturas


def test_email_que_nao_bate_nao_recebe_nada(ctx):
    enviar_cotacao(ctx)
    caixa = ctx.app.state.correio.caixa
    caixa.clear()
    r = _pedir(ctx, email="outra.pessoa@exemplo.com.br")
    assert r.status_code == 202 and r.json() == {"ok": True}       # mesma resposta de quando bate
    assert all(m["To"] != "outra.pessoa@exemplo.com.br" for m in caixa)
    with ctx.app.state.fabrica() as db:
        sol = db.query(SolicitacaoTitular).one()
        assert sol.estado == "sem_correspondencia" and sol.token_hash is None


def test_cpf_sem_pedido_responde_igual(ctx):
    r = _pedir(ctx, cpf=cpf_valido("111222333"))
    assert r.status_code == 202 and r.json() == {"ok": True}


def test_parar_ofertas(ctx):
    enviar_cotacao(ctx, marketing_optin=True)
    _pedir(ctx, tipo="parar_ofertas")
    token = _link(ctx)
    previa = _abrir(ctx, token).json()
    assert previa == {"tipo": "parar_ofertas", "protocolo": previa["protocolo"], "pedidos": 1, "contatos": 0,
                      "ja_feito": False}
    with ctx.app.state.fabrica() as db:
        assert db.query(Lead).one().marketing_optin is True       # abrir não muda nada
    assert _abrir(ctx, token, "confirmar").json() == {"pedidos": 1, "contatos": 0}
    with ctx.app.state.fabrica() as db:
        assert db.query(Lead).one().marketing_optin is False
    assert _abrir(ctx, token, "confirmar").status_code == 410     # link usado


def test_outro_pedido_vira_tarefa_com_prazo(ctx):
    enviar_cotacao(ctx)
    caixa = ctx.app.state.correio.caixa
    caixa.clear()
    sem_texto = _pedir(ctx, tipo="outro")
    assert sem_texto.status_code == 422 and sem_texto.json()["campos"] == ["detalhe"]
    _pedir(ctx, tipo="outro", detalhe="Quero corrigir meu sobrenome.")
    assert caixa[-1]["To"] == EMAIL and "15 dias" in caixa[-1].get_content()

    entrar(ctx)
    h = {"Origin": ORIGEM, "X-CSRF-Token": csrf(ctx)}
    lista = ctx.cliente.get(ADMIN_PATH + "/api/titulares").json()["solicitacoes"]
    sol = lista[0]
    assert sol["estado"] == "aberta" and sol["detalhe"] == "Quero corrigir meu sobrenome."
    assert sol["email"] == EMAIL and sol["confere"] is True and len(sol["pedidos"]) == 1
    assert 14 <= sol["dias_restantes"] <= 15
    assert ctx.cliente.get(ADMIN_PATH + "/api/sessao").json()["titulares_pendentes"] == 1

    url = f"{ADMIN_PATH}/api/titulares/{sol['id']}/concluir"
    assert ctx.cliente.post(url, json={"resposta": ""}, headers=h).status_code == 422
    assert ctx.cliente.post(url, json={"resposta": "Sobrenome corrigido e cliente avisado."}, headers=h).status_code == 200
    assert ctx.cliente.post(url, json={"resposta": "de novo"}, headers=h).status_code == 422
    assert ctx.cliente.get(ADMIN_PATH + "/api/sessao").json()["titulares_pendentes"] == 0


def test_aviso_para_equipe(tmp_path):
    from conftest import montar
    ctx = montar(tmp_path, emails_titulares=("dpo@girocred.com.br",))
    _pedir(ctx, tipo="outro", detalhe="Quero saber com quem meus dados foram compartilhados.")
    aviso = ctx.app.state.correio.caixa[-1]
    assert aviso["To"] == "dpo@girocred.com.br" and "Titulares" in aviso.get_content()
    assert CPF not in aviso.get_content()


def test_link_vencido(ctx):
    enviar_cotacao(ctx)
    _pedir(ctx)
    token = _link(ctx)
    with ctx.app.state.fabrica() as db:
        sol = db.query(SolicitacaoTitular).one()
        sol.token_expira_em = agora() - timedelta(minutes=1)
        db.commit()
    assert _abrir(ctx, token).status_code == 410


def test_validacao_e_origem(ctx):
    assert _pedir(ctx, cpf="11111111111").status_code == 422
    assert _pedir(ctx, tipo="apagar_tudo").status_code == 422
    assert ctx.cliente.post("/api/meus-dados", json={"cpf": CPF, "email": EMAIL, "tipo": "copia"}).status_code == 403
    assert _abrir(ctx, "curto").status_code == 410


def test_limite_por_cpf_e_por_ip(ctx):
    for _ in range(3):
        assert _pedir(ctx).status_code == 202
    assert _pedir(ctx).status_code == 429                         # 3 por CPF por dia
    for i in range(1):
        assert _pedir(ctx, cpf=cpf_valido(f"{300000000 + i}")).status_code == 202
    assert _pedir(ctx, cpf=cpf_valido("400000000")).status_code == 429   # 5 por IP por hora


def test_copia_nao_entrega_provas_scr_de_pedido_excluido(ctx):
    from app import servicos
    from app.db import Lead
    enviar_cotacao(ctx, email="dona@exemplo.com.br")
    with ctx.app.state.fabrica() as db:
        lead = db.query(Lead).one()
        lead.scr_consultado_em = lead.criado_em
        servicos.anonimizar(db, ctx.app.state.cofre, lead, "teste")
        db.commit()
    enviar_cotacao(ctx, email="terceiro@exemplo.com.br")
    ctx.app.state.correio.caixa.clear()
    r = ctx.cliente.post("/api/meus-dados", json={"cpf": "52998224725", "email": "terceiro@exemplo.com.br",
                                                  "tipo": "copia"}, headers={"Origin": ORIGEM})
    assert r.status_code == 202
    token = re.search(r"#t=([A-Za-z0-9_-]+)", ctx.app.state.correio.caixa[-1].get_content()).group(1)
    dados = ctx.cliente.post("/api/meus-dados/abrir", json={"token": token}, headers={"Origin": ORIGEM}).json()["dados"]
    assert "provas_de_autorizacao_scr_guardadas" not in dados


def _pedir_de_outro_site(ctx, rota="/api/meus-dados"):
    return ctx.cliente.post(rota, content="x", headers={"Origin": "https://outro-site.example",
                                                        "Content-Type": "text/plain"})


def test_pedido_de_outro_site_nao_gasta_o_limite(ctx):
    for _ in range(6):
        assert _pedir_de_outro_site(ctx).status_code == 415
    for _ in range(2):
        r = ctx.cliente.post("/api/meus-dados", json={"cpf": CPF, "email": EMAIL, "tipo": "copia"},
                             headers={"Origin": "https://outro-site.example"})
        assert r.status_code == 403
    assert _pedir(ctx).status_code == 202


def test_link_de_outro_site_nao_gasta_o_limite(ctx):
    enviar_cotacao(ctx)
    ctx.app.state.correio.caixa.clear()
    assert _pedir(ctx).status_code == 202
    token = _link(ctx)
    for _ in range(21):
        assert _pedir_de_outro_site(ctx, "/api/meus-dados/abrir").status_code == 410
    assert _abrir(ctx, token).status_code == 200


def test_cpf_com_outros_emails_nao_bloqueia_o_titular(ctx):
    for i in range(3):
        assert _pedir(ctx, email=f"outra{i}@exemplo.com.br").status_code == 202
    assert _pedir(ctx).status_code == 202


def test_teto_diario_so_por_cpf(tmp_path):
    from conftest import montar
    ctx = montar(tmp_path, na_vercel=True)

    def pedir(i):
        return ctx.cliente.post("/api/meus-dados", json={"cpf": CPF, "email": f"p{i}@exemplo.com.br", "tipo": "copia"},
                                headers={"Origin": ORIGEM, "X-Forwarded-For": f"198.51.100.{i + 1}"})
    for i in range(10):                     # um IP por pedido: o limite por IP não interfere
        assert pedir(i).status_code == 202
    assert pedir(50).status_code == 429
