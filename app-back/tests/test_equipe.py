"""Convites que expiram, redefinição de acesso e gestão da equipe."""
import re
from datetime import timedelta

import pyotp
import pytest

from app.db import Admin, Convite, RegistroAcesso, agora
from conftest import ADMIN_PATH, ORIGEM, SENHA, csrf, entrar

NOVA_SENHA = "Cafe-com-pao-de-queijo-42"


def _admin(ctx):
    entrar(ctx)
    return {"Origin": ORIGEM, "X-CSRF-Token": csrf(ctx)}


def _convidar(ctx, h, **mudancas):
    corpo = {"usuario": "bia.souza", "papel": "analista", "validade_horas": 48}
    corpo.update(mudancas)
    return ctx.cliente.post(ADMIN_PATH + "/api/convites", json=corpo, headers=h)


def _segredo(link):
    return link.split("#", 1)[1]


def _abrir(ctx, segredo):
    return ctx.cliente.post(ADMIN_PATH + "/convite/abrir", json={"token": segredo}, headers={"Origin": ORIGEM})


def _chave(tela):
    return tela["chave"].replace(" ", "")


def test_convite_do_inicio_ao_fim(ctx):
    h = _admin(ctx)
    r = _convidar(ctx, h, email="bia@empresa.com.br")
    assert r.status_code == 201
    dados = r.json()
    assert dados["email_enviado"] is True
    assert dados["link"].startswith(f"{ORIGEM}{ADMIN_PATH}/convite#")
    segredo = _segredo(dados["link"])

    # Só o hash do segredo fica no banco
    with ctx.app.state.fabrica() as db:
        convite = db.query(Convite).one()
        assert convite.token_hash != segredo and segredo not in (convite.email_enc or "")

    # O e-mail leva o link (é o canal combinado) e não leva senha nem chave
    msg = ctx.app.state.correio.caixa[-1]
    assert msg["To"] == "bia@empresa.com.br" and segredo in msg.get_content()

    # A página do convite abre sem login e não carrega o segredo no endereço
    pagina = ctx.cliente.get(ADMIN_PATH + "/convite")
    assert pagina.status_code == 200 and "convite.js" in pagina.text
    assert ctx.cliente.get(ADMIN_PATH + "/static/convite.js").status_code == 200

    tela = _abrir(ctx, segredo).json()
    assert tela["usuario"] == "bia.souza" and tela["papel"] == "Analista" and tela["convidado_por"] == "enzo.admin"
    assert tela["qr"].startswith("data:image/svg+xml")
    assert _abrir(ctx, segredo).json()["chave"] == tela["chave"]        # reabrir mostra a mesma chave
    totp = pyotp.TOTP(_chave(tela))

    aceitar = ADMIN_PATH + "/convite/aceitar"
    fraca = ctx.cliente.post(aceitar, json={"token": segredo, "senha": "bia.souza123", "codigo": totp.now()},
                             headers={"Origin": ORIGEM})
    assert fraca.status_code == 422 and "Senha recusada" in fraca.json()["erro"]
    errado = ctx.cliente.post(aceitar, json={"token": segredo, "senha": NOVA_SENHA, "codigo": "000000"},
                              headers={"Origin": ORIGEM})
    assert errado.status_code == 422
    ok = ctx.cliente.post(aceitar, json={"token": segredo, "senha": NOVA_SENHA, "codigo": totp.now()},
                          headers={"Origin": ORIGEM})
    assert ok.status_code == 200 and ok.json()["usuario"] == "bia.souza"

    # O link morre depois de usado
    assert _abrir(ctx, segredo).status_code == 410
    with ctx.app.state.fabrica() as db:
        nova = db.query(Admin).filter_by(usuario="bia.souza").one()
        assert nova.papel == "analista" and nova.ativo
        convite = db.query(Convite).one()
        assert convite.usado_em and convite.totp_pendente_enc is None and convite.email_enc is None
        # O segredo nunca aparece nos registros de acesso
        assert not any(segredo in r.rota for r in db.query(RegistroAcesso).all())

    # A nova pessoa entra com a senha criada e o próximo código
    ctx.segredos["bia.souza"] = _chave(tela)
    assert entrar(ctx, usuario="bia.souza", senha=NOVA_SENHA).status_code == 204

    acoes = [x["acao"] for x in _registros_auditoria(ctx)]
    assert "convite_criado" in acoes and "convite_aceito" in acoes


def _registros_auditoria(ctx):
    entrar(ctx)
    return ctx.cliente.get(ADMIN_PATH + "/api/auditoria").json()["registros"]


def test_so_administrador_convida(ctx):
    entrar(ctx, usuario="ana.analista")
    h = {"Origin": ORIGEM, "X-CSRF-Token": csrf(ctx)}
    assert _convidar(ctx, h).status_code == 404
    assert ctx.cliente.get(ADMIN_PATH + "/api/equipe").status_code == 404


def test_convite_exige_csrf_e_valida_campos(ctx):
    h = _admin(ctx)
    assert ctx.cliente.post(ADMIN_PATH + "/api/convites", json={"usuario": "x.y", "papel": "analista",
                                                                "validade_horas": 48},
                            headers={"Origin": ORIGEM}).status_code == 403
    assert _convidar(ctx, h, usuario="Nome Com Espaço").status_code == 422
    assert _convidar(ctx, h, usuario="enzo.admin").status_code == 422      # já existe
    assert _convidar(ctx, h, papel="dono").status_code == 422
    assert _convidar(ctx, h, validade_horas=1000).status_code == 422
    assert _convidar(ctx, h, email="sem-arroba").status_code == 422


def test_convite_vencido_ou_cancelado_nao_abre(ctx):
    h = _admin(ctx)
    primeiro = _segredo(_convidar(ctx, h).json()["link"])
    segundo = _convidar(ctx, h).json()                 # novo convite para o mesmo usuário cancela o anterior
    assert _abrir(ctx, primeiro).status_code == 410
    assert _abrir(ctx, _segredo(segundo["link"])).status_code == 200

    cancelar = ctx.cliente.post(f"{ADMIN_PATH}/api/convites/{segundo['id']}/cancelar", headers=h)
    assert cancelar.status_code == 200
    assert _abrir(ctx, _segredo(segundo["link"])).status_code == 410

    terceiro = _convidar(ctx, h, usuario="caio.lima").json()
    with ctx.app.state.fabrica() as db:
        convite = db.get(Convite, terceiro["id"])
        convite.expira_em = agora() - timedelta(minutes=1)
        db.commit()
    assert _abrir(ctx, _segredo(terceiro["link"])).status_code == 410

    estados = {c["usuario"] + ":" + c["estado"] for c in ctx.cliente.get(ADMIN_PATH + "/api/equipe").json()["convites"]}
    assert {"bia.souza:cancelado", "caio.lima:vencido"} <= estados


@pytest.mark.parametrize("token", ["", "curto", "x" * 101, "a" * 40 + "!"])
def test_segredo_malformado(ctx, token):
    assert _abrir(ctx, token).status_code == 410


def test_codigos_errados_demais_cancelam_o_convite(ctx):
    h = _admin(ctx)
    segredo = _segredo(_convidar(ctx, h).json()["link"])
    _abrir(ctx, segredo)
    for _ in range(10):
        r = ctx.cliente.post(ADMIN_PATH + "/convite/aceitar",
                             json={"token": segredo, "senha": NOVA_SENHA, "codigo": "123456"}, headers={"Origin": ORIGEM})
    assert r.status_code == 422 and "cancelado" in r.json()["erro"]
    assert _abrir(ctx, segredo).status_code == 410


def test_redefinir_acesso_troca_senha_e_derruba_sessoes(ctx):
    h = _admin(ctx)
    with ctx.app.state.fabrica() as db:
        ana_id = db.query(Admin).filter_by(usuario="ana.analista").one().id
    r = ctx.cliente.post(f"{ADMIN_PATH}/api/equipe/{ana_id}/redefinir", json={"validade_horas": 24}, headers=h)
    assert r.status_code == 201
    segredo = _segredo(r.json()["link"])
    tela = _abrir(ctx, segredo).json()
    assert tela["tipo"] == "redefinir" and tela["usuario"] == "ana.analista"
    totp = pyotp.TOTP(_chave(tela))
    ok = ctx.cliente.post(ADMIN_PATH + "/convite/aceitar",
                          json={"token": segredo, "senha": NOVA_SENHA, "codigo": totp.now()}, headers={"Origin": ORIGEM})
    assert ok.status_code == 200
    # A senha antiga deixa de valer
    ctx.segredos["ana.analista"] = _chave(tela)
    assert entrar(ctx, usuario="ana.analista", senha=SENHA).status_code == 401
    assert entrar(ctx, usuario="ana.analista", senha=NOVA_SENHA).status_code == 204


def test_desativar_reativar_e_travas(ctx):
    h = _admin(ctx)
    with ctx.app.state.fabrica() as db:
        eu = db.query(Admin).filter_by(usuario="enzo.admin").one().id
        ana = db.query(Admin).filter_by(usuario="ana.analista").one().id
    assert ctx.cliente.post(f"{ADMIN_PATH}/api/equipe/{eu}/desativar", headers=h).status_code == 422
    assert ctx.cliente.post(f"{ADMIN_PATH}/api/equipe/{ana}/desativar", headers=h).status_code == 200
    # quem está desativado não recebe redefinição de acesso
    assert ctx.cliente.post(f"{ADMIN_PATH}/api/equipe/{ana}/redefinir", json={"validade_horas": 24},
                            headers=h).status_code == 422
    assert entrar(ctx, usuario="ana.analista").status_code == 401
    h = _admin(ctx)
    assert ctx.cliente.post(f"{ADMIN_PATH}/api/equipe/{ana}/reativar", headers=h).status_code == 200
    assert entrar(ctx, usuario="ana.analista").status_code == 204
    assert ctx.cliente.post(f"{ADMIN_PATH}/api/equipe/99999/desativar", headers=_admin(ctx)).status_code == 404


def test_rotina_diaria_apaga_chave_de_convite_vencido(ctx):
    h = _admin(ctx)
    dados = _convidar(ctx, h).json()
    _abrir(ctx, _segredo(dados["link"]))
    with ctx.app.state.fabrica() as db:
        convite = db.get(Convite, dados["id"])
        assert convite.totp_pendente_enc
        convite.expira_em = agora() - timedelta(hours=1)
        db.commit()
        from app import servicos
        servicos.expurgar(db, ctx.app.state.cofre, ctx.cfg)
        db.commit()
        assert db.get(Convite, dados["id"]).totp_pendente_enc is None


def test_link_do_convite_nao_vai_para_o_registro_de_acesso(ctx):
    h = _admin(ctx)
    link = _convidar(ctx, h).json()["link"]
    assert re.search(r"/convite#[A-Za-z0-9_-]{40,}$", link)


def test_pedido_de_outro_site_nao_gasta_o_limite_do_convite(ctx):
    h = _admin(ctx)
    segredo = _segredo(_convidar(ctx, h, email="bia@empresa.com.br").json()["link"])
    for _ in range(31):
        r = ctx.cliente.post(ADMIN_PATH + "/convite/abrir", content="x",
                             headers={"Origin": "https://outro-site.example", "Content-Type": "text/plain"})
        assert r.status_code == 410
    assert _abrir(ctx, segredo).status_code == 200
