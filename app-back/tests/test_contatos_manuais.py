"""Contato cadastrado à mão na aba Contatos: validação, CPF repetido, sigilo, vida útil e direitos do titular."""
import re
from datetime import timedelta

from app import cli, servicos
from app.db import Auditoria, Base, ContatoManual, Nota, agora
from app.seguranca import Cofre, gerar_chave_dados
from conftest import ADMIN_PATH, ORIGEM, cpf_valido, csrf, entrar, enviar_cotacao

CPF = cpf_valido("123456789")
CONTATO = {"nome": "João Pedro Almeida", "cpf": CPF[:3] + "." + CPF[3:6] + "." + CPF[6:9] + "-" + CPF[9:],
           "celular": "(21) 99876-5432", "email": "Joao.Pedro@Exemplo.com.br", "origem": "telefone",
           "pediu_contato": True}


def _cabecalhos(ctx):
    return {"Origin": ORIGEM, "X-CSRF-Token": csrf(ctx)}


def _cadastrar(ctx, **mudancas):
    corpo = dict(CONTATO)
    corpo.update(mudancas)
    return ctx.cliente.post(ADMIN_PATH + "/api/contatos", json=corpo, headers=_cabecalhos(ctx))


def _manuais(ctx):
    return [c for c in ctx.cliente.get(ADMIN_PATH + "/api/contatos").json()["contatos"] if c["tipo"] == "manual"]


def test_cadastrar_contato_aparece_na_lista_com_prioridade(ctx):
    entrar(ctx)
    r = _cadastrar(ctx)
    assert r.status_code == 201, r.text
    c = r.json()
    assert c["tipo"] == "manual" and c["nome"] == "João Pedro Almeida"
    assert c["celular"] == "(21) 99876-5432" and c["celular_digitos"] == "21998765432"
    assert c["email"] == "joao.pedro@exemplo.com.br"
    assert c["cpf_mascarado"] == CPF[:3] + ".***.***-" + CPF[9:]           # a lista não mostra o CPF inteiro
    assert c["origem_rotulo"] == "Ligação" and c["cadastrado_por"] == "enzo.admin"
    assert c["prioridade"] == "alta" and c["status"] is None and c["valor"] is None

    lista = ctx.cliente.get(ADMIN_PATH + "/api/contatos").json()["contatos"]
    assert [x["id"] for x in lista if x["tipo"] == "manual"] == [c["id"]]

    # Fica cifrado no banco, como os pedidos.
    with ctx.app.state.fabrica() as db:
        linha = db.query(ContatoManual).one()
        for campo in (linha.nome_enc, linha.cpf_enc, linha.celular_enc, linha.email_enc):
            assert "João" not in campo and CPF not in campo and "21998765432" not in campo and "joao" not in campo
        acoes = [a.acao for a in db.query(Auditoria).all()]
        assert "contato_manual_criado" in acoes
        detalhe = db.query(Auditoria).filter_by(acao="contato_manual_criado").one().detalhe
        assert "João" not in detalhe and CPF not in detalhe

    # Depois de 24 horas sem contato vira urgente; ao marcar como contatado, cai para média.
    with ctx.app.state.fabrica() as db:
        linha = db.query(ContatoManual).one()
        linha.criado_em = agora() - timedelta(hours=30)
        db.commit()
    assert _manuais(ctx)[0]["prioridade"] == "urgente"
    url = ADMIN_PATH + f"/api/contatos/{c['id']}/contatado"
    feito = ctx.cliente.post(url, json={"contatado": True}, headers=_cabecalhos(ctx)).json()
    assert feito["prioridade"] == "media" and feito["contatado_por"] == "enzo.admin" and feito["contatado_em"]
    volta = ctx.cliente.post(url, json={"contatado": False}, headers=_cabecalhos(ctx)).json()
    assert volta["prioridade"] == "urgente" and volta["contatado_em"] is None


def test_os_quatro_dados_sao_obrigatorios_e_validados(ctx):
    entrar(ctx)
    casos = {
        "nome": [None, "", "João", "João 123"],
        "cpf": [None, "", "123.456.789-00", "11111111111"],
        "celular": [None, "", "2133334444", "(21) 9876-543", "telefone"],
        "email": [None, "", "joao@", "joao arroba exemplo.com"],
    }
    for campo, valores in casos.items():
        for valor in valores:
            corpo = dict(CONTATO)
            if valor is None:
                corpo.pop(campo)
            else:
                corpo[campo] = valor
            r = ctx.cliente.post(ADMIN_PATH + "/api/contatos", json=corpo, headers=_cabecalhos(ctx))
            assert r.status_code == 422, (campo, valor)
            assert r.json()["campos"] == [campo], (campo, valor, r.json())
    for corpo in ({**CONTATO, "pediu_contato": False}, {**CONTATO, "origem": "lista_comprada"},
                  {**CONTATO, "observacao": "x"}):
        assert ctx.cliente.post(ADMIN_PATH + "/api/contatos", json=corpo, headers=_cabecalhos(ctx)).status_code == 422
    sem_origem = {k: v for k, v in CONTATO.items() if k != "origem"}
    r = ctx.cliente.post(ADMIN_PATH + "/api/contatos", json=sem_origem, headers=_cabecalhos(ctx))
    assert r.status_code == 201 and r.json()["origem_rotulo"] == "Não informado"


def test_cpf_repetido_nao_entra_duas_vezes(ctx):
    enviar_cotacao(ctx)                                  # pedido com o CPF 529.982.247-25
    entrar(ctx)
    r = _cadastrar(ctx, cpf="52998224725")
    assert r.status_code == 409
    erro = r.json()
    assert erro["campos"] == ["cpf"] and erro["protocolo"].startswith("GC-") and erro["lead_id"]
    assert _cadastrar(ctx).status_code == 201
    de_novo = _cadastrar(ctx, nome="Outra Pessoa Qualquer", email="outra@exemplo.com.br")
    assert de_novo.status_code == 409 and "já está nos contatos" in de_novo.json()["erro"]


def test_exige_login_csrf_e_admin_para_excluir(ctx):
    assert ctx.cliente.post(ADMIN_PATH + "/api/contatos", json=CONTATO, headers={"Origin": ORIGEM}).status_code == 404
    entrar(ctx, usuario="ana.analista")
    assert ctx.cliente.post(ADMIN_PATH + "/api/contatos", json=CONTATO, headers={"Origin": ORIGEM}).status_code == 403
    sem_origem = {"X-CSRF-Token": csrf(ctx)}
    assert ctx.cliente.post(ADMIN_PATH + "/api/contatos", json=CONTATO, headers=sem_origem).status_code == 403
    r = _cadastrar(ctx)                                  # analista cadastra
    assert r.status_code == 201 and r.json()["cadastrado_por"] == "ana.analista"
    contato_id = r.json()["id"]
    excluir = ADMIN_PATH + f"/api/contatos/{contato_id}/excluir"
    assert ctx.cliente.post(excluir, headers=_cabecalhos(ctx)).status_code == 404     # analista não exclui
    entrar(ctx)
    assert ctx.cliente.post(excluir, headers={"Origin": ORIGEM}).status_code == 403
    assert ctx.cliente.post(excluir, headers=_cabecalhos(ctx)).status_code == 204
    assert _manuais(ctx) == []
    assert ctx.cliente.post(excluir, headers=_cabecalhos(ctx)).status_code == 404
    assert ctx.cliente.post(ADMIN_PATH + "/api/contatos/" + "x" * 40 + "/contatado", json={"contatado": True},
                            headers=_cabecalhos(ctx)).status_code == 404


def test_quando_a_pessoa_manda_o_formulario_vira_pedido(ctx):
    entrar(ctx)
    assert _cadastrar(ctx, cpf="52998224725", email="maria@exemplo.com.br", nome="Maria Teste da Silva").status_code == 201
    assert len(_manuais(ctx)) == 1
    assert enviar_cotacao(ctx).status_code == 201                    # mesmo CPF pelo site
    assert _manuais(ctx) == []                                       # some dos cadastros manuais...
    pedidos = [c for c in ctx.cliente.get(ADMIN_PATH + "/api/contatos").json()["contatos"] if c["tipo"] == "pedido"]
    assert len(pedidos) == 1                                         # ...e o pedido passa a valer
    lead_id = pedidos[0]["id"]
    ficha = ctx.cliente.get(ADMIN_PATH + f"/api/leads/{lead_id}").json()
    assert any("cadastrou o contato à mão" in n["texto"] for n in ficha["notas"])
    with ctx.app.state.fabrica() as db:
        assert db.query(Nota).count() == 1
        assert db.query(Auditoria).filter_by(acao="contato_manual_virou_pedido").count() == 1


def test_titular_ve_e_apaga_o_cadastro_manual(ctx):
    entrar(ctx)
    assert _cadastrar(ctx).status_code == 201
    caixa = ctx.app.state.correio.caixa
    caixa.clear()
    # Cópia dos dados: CPF e e-mail batem com o cadastro manual (sem pedido pelo site).
    r = ctx.cliente.post("/api/meus-dados", json={"cpf": CPF, "email": "joao.pedro@exemplo.com.br", "tipo": "copia"},
                         headers={"Origin": ORIGEM})
    assert r.status_code == 202
    token = re.search(r"/meus-dados\.html#t=([A-Za-z0-9_-]+)", caixa[-1].get_content()).group(1)
    copia = ctx.cliente.post("/api/meus-dados/abrir", json={"token": token}, headers={"Origin": ORIGEM}).json()["dados"]
    assert copia["pedidos"] == []
    manual = copia["contatos_cadastrados_pela_equipe"][0]
    assert manual["nome"] == "João Pedro Almeida" and manual["como_chegou"] == "Ligação"
    assert manual["cpf"] == f"{CPF[:3]}.{CPF[3:6]}.{CPF[6:9]}-{CPF[9:]}"
    assert "cadastro feito pela equipe" in copia["origem_dos_dados"]

    # Pedido de titular aparece no CRM avisando que há cadastro manual com esse CPF.
    sols = ctx.cliente.get(ADMIN_PATH + "/api/titulares").json()["solicitacoes"]
    assert sols[0]["contatos_manuais"] == 1

    # Parar ofertas: o cadastro manual é apagado (ninguém liga mais por causa dele).
    caixa.clear()
    ctx.cliente.post("/api/meus-dados", json={"cpf": CPF, "email": "joao.pedro@exemplo.com.br", "tipo": "parar_ofertas"},
                     headers={"Origin": ORIGEM})
    token = re.search(r"/meus-dados\.html#t=([A-Za-z0-9_-]+)", caixa[-1].get_content()).group(1)
    tela = ctx.cliente.post("/api/meus-dados/abrir", json={"token": token}, headers={"Origin": ORIGEM}).json()
    assert tela["contatos"] == 1
    feito = ctx.cliente.post("/api/meus-dados/confirmar", json={"token": token}, headers={"Origin": ORIGEM})
    assert feito.json() == {"pedidos": 0, "contatos": 1}
    assert _manuais(ctx) == []


def test_cadastro_manual_sai_no_prazo_de_retencao(ctx):
    entrar(ctx)
    assert _cadastrar(ctx).status_code == 201
    with ctx.app.state.fabrica() as db:
        linha = db.query(ContatoManual).one()
        assert (linha.retencao_ate - linha.criado_em).days == ctx.cfg.retencao_leads_dias
        linha.retencao_ate = agora() - timedelta(minutes=1)
        db.commit()
        resultado = servicos.expurgar(db, ctx.app.state.cofre, ctx.cfg)
        db.commit()
        assert resultado["contatos_manuais_apagados"] == 1
        assert db.query(ContatoManual).count() == 0


def test_troca_de_chave_recifra_os_contatos_manuais(ctx, monkeypatch):
    # Toda coluna *_enc precisa estar na troca de chave (a da auditoria fica de fora de propósito).
    cobertas = {(m.__tablename__, c) for m, cols in cli.CAMPOS_CIFRADOS.items() for c in cols}
    cifradas = {(t.name, c.name) for t in Base.metadata.tables.values() for c in t.columns if c.name.endswith("_enc")}
    assert cifradas - cobertas == {("auditoria", "ip_enc")}

    entrar(ctx)
    assert _cadastrar(ctx).status_code == 201
    nova = gerar_chave_dados()
    cofre = Cofre((nova, *ctx.cfg.chaves_dados), ctx.cfg.chave_indice)
    monkeypatch.setattr(cli, "_contexto", lambda: (ctx.cfg, ctx.app.state.fabrica, cofre))
    assert cli.rotacionar(None) == 0
    so_a_nova = Cofre((nova,), ctx.cfg.chave_indice)
    with ctx.app.state.fabrica() as db:
        linha = db.query(ContatoManual).one()
        assert so_a_nova.decifrar(linha.nome_enc) == "João Pedro Almeida"
        assert so_a_nova.decifrar(linha.cpf_enc) == CPF and linha.cpf_indice == so_a_nova.indice(CPF)


def test_pedido_com_dados_diferentes_nao_apaga_o_cadastro(ctx):
    entrar(ctx)
    assert _cadastrar(ctx, cpf="52998224725", email="real@exemplo.com.br", celular="11933334444").status_code == 201
    ctx.cliente.cookies.clear()
    assert enviar_cotacao(ctx, email="outro@exemplo.com.br", celular="11911112222").status_code == 201
    assert len(_manuais_no_banco(ctx)) == 1
    with ctx.app.state.fabrica() as db:
        assert db.query(Auditoria).filter_by(acao="contato_manual_divergente").count() == 1


def _manuais_no_banco(ctx):
    from app.db import ContatoManual
    with ctx.app.state.fabrica() as db:
        return db.query(ContatoManual).all()
