"""Parceiros: link /p/<código> que leva ao formulário e marca a indicação no pedido."""
from datetime import timedelta

from app import estatisticas, parceiros
from app.db import Auditoria, CliqueParceiroDia, LeadParceiro, MarcaParceiroDia, agora
from conftest import ADMIN_PATH, ORIGEM, UA, csrf, enviar_cotacao, entrar, cpf_valido

NAVEGADOR = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0 Safari/537.36"


def _admin(ctx):
    entrar(ctx)
    return {"Origin": ORIGEM, "X-CSRF-Token": csrf(ctx)}


def _criar(ctx, h, nome="Contabilidade Silva"):
    return ctx.cliente.post(ADMIN_PATH + "/api/parceiros", json={"nome": nome}, headers=h)


def _clicar(ctx, codigo, ua=NAVEGADOR, metodo="GET"):
    return ctx.cliente.request(metodo, f"/p/{codigo}", headers={"User-Agent": ua}, follow_redirects=False)


def _numeros(ctx, dias=30):
    r = ctx.cliente.get(ADMIN_PATH + f"/api/parceiros?dias={dias}")
    assert r.status_code == 200
    return {p["codigo"]: p for p in r.json()["parceiros"]}


def test_criar_parceiro_gera_link_e_botao(ctx):
    h = _admin(ctx)
    r = _criar(ctx, h)
    assert r.status_code == 201
    p = r.json()
    assert parceiros.codigo_valido(p["codigo"])
    assert p["link"] == f"{ORIGEM}/p/{p['codigo']}"
    # O botão é um link comum: sem script, sem imagem nossa, sem nada que rode no site do parceiro.
    assert p["botao"].startswith(f'<a href="{p["link"]}"') and "<script" not in p["botao"] and "<img" not in p["botao"]
    assert "Fazer cotação na GiroCred" in p["botao"]
    # Nome repetido entre os ativos: recusa, sem diferenciar maiúsculas.
    assert _criar(ctx, h, "contabilidade silva").status_code == 409
    # Nome com marcação: recusado
    assert _criar(ctx, h, "<b>Parceiro</b>").status_code == 422
    with ctx.app.state.fabrica() as db:
        assert db.query(Auditoria).filter_by(acao="parceiro_criado").count() == 1


def test_so_administrador_gerencia_parceiros(ctx):
    entrar(ctx, "ana.analista")
    h = {"Origin": ORIGEM, "X-CSRF-Token": csrf(ctx)}
    assert ctx.cliente.get(ADMIN_PATH + "/api/parceiros").status_code == 404
    assert _criar(ctx, h).status_code == 404
    # Sem login, nada: o mesmo 404 de qualquer endereço.
    ctx.cliente.cookies.clear()
    assert ctx.cliente.get(ADMIN_PATH + "/api/parceiros").status_code == 404


def test_criar_exige_csrf_e_origem(ctx):
    h = _admin(ctx)
    assert ctx.cliente.post(ADMIN_PATH + "/api/parceiros", json={"nome": "Loja X"},
                            headers={"Origin": ORIGEM}).status_code == 403
    assert ctx.cliente.post(ADMIN_PATH + "/api/parceiros", json={"nome": "Loja X"},
                            headers={**h, "Origin": "https://outro-site.com"}).status_code == 403


def test_link_leva_ao_formulario_e_conta_cliques(ctx):
    h = _admin(ctx)
    codigo = _criar(ctx, h).json()["codigo"]

    r = _clicar(ctx, codigo)
    assert r.status_code == 302
    assert r.headers["location"] == f"/?parceiro={codigo}#cotacao"
    assert r.headers["cache-control"] == "no-store"
    _clicar(ctx, codigo)                                   # mesma pessoa de novo
    _clicar(ctx, codigo, ua="Mozilla/5.0 (iPhone; CPU iPhone OS 18_0) AppleWebKit/605.1.15 Mobile/15E148")
    _clicar(ctx, codigo, ua="facebookexternalhit/1.1")    # pré-visualização de link: não conta
    _clicar(ctx, codigo, metodo="HEAD")                    # verificador de link: não conta
    n = _numeros(ctx)[codigo]
    assert (n["cliques"], n["pessoas"]) == (3, 2)

    # A marca do dia é anônima e some no dia seguinte, junto com o sal.
    with ctx.app.state.fabrica() as db:
        marca = db.query(MarcaParceiroDia).first().marca
        assert len(marca) == 64 and "127.0.0.1" not in marca
        estatisticas.apagar_marcas_antigas(db, agora() + timedelta(days=1))
        db.commit()
        assert db.query(MarcaParceiroDia).count() == 0
        assert db.query(CliqueParceiroDia).count() == 1   # os totais ficam


def test_codigo_desconhecido_ou_desativado_ainda_chega_ao_formulario(ctx):
    h = _admin(ctx)
    p = _criar(ctx, h).json()
    for codigo in ("zzzzzzzz", "nao-existe", "ABCDEFGH1", "%3Cscript%3E"):
        r = _clicar(ctx, codigo)
        assert r.status_code == 302 and r.headers["location"] == "/#cotacao"
    # Maiúsculas viram minúsculas (código digitado à mão)
    assert _clicar(ctx, p["codigo"].upper()).headers["location"] == f"/?parceiro={p['codigo']}#cotacao"

    assert ctx.cliente.post(ADMIN_PATH + f"/api/parceiros/{p['id']}/desativar", headers=h).status_code == 200
    r = _clicar(ctx, p["codigo"])
    assert r.headers["location"] == "/#cotacao"
    assert _numeros(ctx)[p["codigo"]]["cliques"] == 1      # só o clique de antes de desativar
    # Reativar volta a valer; com outro ativo de mesmo nome, recusa.
    assert _criar(ctx, h, "Contabilidade Silva").status_code == 201
    assert ctx.cliente.post(ADMIN_PATH + f"/api/parceiros/{p['id']}/reativar", headers=h).status_code == 409
    assert ctx.cliente.post(ADMIN_PATH + "/api/parceiros/999999/desativar", headers=h).status_code == 404


def test_cotacao_pelo_link_fica_marcada_com_o_parceiro(ctx):
    h = _admin(ctx)
    p = _criar(ctx, h).json()
    outro = _criar(ctx, h, "Imobiliária Centro").json()
    ctx.cliente.post(ADMIN_PATH + f"/api/parceiros/{outro['id']}/desativar", headers=h)

    assert enviar_cotacao(ctx, parceiro=p["codigo"]).status_code == 201
    # Código fora do formato, desconhecido ou desativado: a cotação entra, sem indicação.
    assert enviar_cotacao(ctx, cpf=cpf_valido("111444777"), parceiro="<script>").status_code == 201
    assert enviar_cotacao(ctx, cpf=cpf_valido("222555888"), parceiro="zzzzzzzz").status_code == 201
    assert enviar_cotacao(ctx, cpf=cpf_valido("333666999"), parceiro=outro["codigo"]).status_code == 201
    assert enviar_cotacao(ctx, cpf=cpf_valido("444777000"), parceiro="x" * 65).status_code == 422

    with ctx.app.state.fabrica() as db:
        assert db.query(LeadParceiro).count() == 1
        registro = db.query(Auditoria).filter_by(acao="lead_recebido").order_by(Auditoria.id).first()
        assert registro.detalhe == f"indicado por Contabilidade Silva ({p['codigo']})"

    leads = ctx.cliente.get(ADMIN_PATH + "/api/leads").json()["leads"]
    marcados = [l for l in leads if l["parceiro"]]
    assert len(marcados) == 1 and marcados[0]["parceiro"] == "Contabilidade Silva"
    ficha = ctx.cliente.get(ADMIN_PATH + f"/api/leads/{marcados[0]['id']}").json()
    assert ficha["parceiro"] == {"nome": "Contabilidade Silva", "codigo": p["codigo"], "ativo": True}

    # Números do parceiro: pedido, aprovado e contratado
    lead_id = marcados[0]["id"]
    for etapa in ("em_analise", "aprovado", "contratado"):
        assert ctx.cliente.post(ADMIN_PATH + f"/api/leads/{lead_id}/status", json={"status": etapa},
                                headers=h).status_code == 200
    n = _numeros(ctx, 7)[p["codigo"]]
    assert (n["pedidos"], n["aprovados"], n["contratados"]) == (1, 1, 1)
    assert _numeros(ctx, 365)[outro["codigo"]]["pedidos"] == 0
    # Período escolhido pelas datas: hoje conta; ontem não tem nada.
    hoje_d = estatisticas.hoje_local()
    ontem = (hoje_d - timedelta(days=1)).isoformat()
    por_data = ctx.cliente.get(ADMIN_PATH + f"/api/parceiros?de={hoje_d.isoformat()}&ate={hoje_d.isoformat()}").json()
    assert {x["codigo"]: x["pedidos"] for x in por_data["parceiros"]}[p["codigo"]] == 1 and por_data["dias"] == 1
    so_ontem = ctx.cliente.get(ADMIN_PATH + f"/api/parceiros?de={ontem}&ate={ontem}").json()
    assert so_ontem["totais"]["pedidos"] == 0
    assert ctx.cliente.get(ADMIN_PATH + "/api/parceiros?de=2020-01-01&ate=2020-01-02").status_code == 422

    # Relatório: coluna do parceiro e resumo por origem (sem dados pessoais)
    hoje = estatisticas.hoje_local().isoformat()
    rel = ctx.cliente.get(ADMIN_PATH + f"/api/relatorio?de={hoje}&ate={hoje}").json()
    assert sorted(x["parceiro"] or "" for x in rel["pedidos"]) == ["", "", "", "Contabilidade Silva"]
    assert rel["por_parceiro"][0] == {"parceiro": "Contabilidade Silva", "pedidos": 1, "contratados": 1}
    assert rel["por_parceiro"][-1] == {"parceiro": None, "pedidos": 3, "contratados": 0}


def test_indicacao_continua_contando_depois_de_anonimizar(ctx):
    h = _admin(ctx)
    p = _criar(ctx, h).json()
    enviar_cotacao(ctx, parceiro=p["codigo"])
    lead = ctx.cliente.get(ADMIN_PATH + "/api/leads").json()["leads"][0]
    r = ctx.cliente.post(ADMIN_PATH + f"/api/leads/{lead['id']}/excluir", json={"confirmacao": lead["protocolo"]},
                         headers=h)
    assert r.status_code == 204
    assert ctx.cliente.get(ADMIN_PATH + "/api/leads").json()["leads"] == []
    assert _numeros(ctx)[p["codigo"]]["pedidos"] == 1       # o número fica; o dado pessoal, não


def test_periodo_invalido(ctx):
    _admin(ctx)
    assert ctx.cliente.get(ADMIN_PATH + "/api/parceiros?dias=15").status_code == 422


def test_limite_de_cliques_por_ip(ctx):
    h = _admin(ctx)
    codigo = _criar(ctx, h).json()["codigo"]
    for i in range(parceiros.LIMITE_CLIQUES_IP_HORA + 5):
        assert _clicar(ctx, codigo, ua=f"{NAVEGADOR} v{i}").status_code == 302   # o visitante sempre passa
    assert _numeros(ctx)[codigo]["cliques"] == parceiros.LIMITE_CLIQUES_IP_HORA   # mas não infla a conta


def test_usuario_do_teste_e_navegador(ctx):
    """Garantia de que o UA padrão dos testes não é tratado como robô (senão os outros testes não valeriam)."""
    assert estatisticas.e_visita_de_pessoa("GET", NAVEGADOR, {})
    assert UA


def test_copia_dos_dados_mostra_quem_indicou(ctx):
    """LGPD, art. 18, II: a cópia traz também o registro de qual parceiro indicou o pedido."""
    from app import titulares
    from app.db import SolicitacaoTitular
    h = _admin(ctx)
    p = _criar(ctx, h).json()
    enviar_cotacao(ctx, parceiro=p["codigo"])
    assert ctx.cliente.post("/api/meus-dados", json={"cpf": "52998224725", "email": "maria@exemplo.com.br",
                                                     "tipo": "copia"}, headers={"Origin": ORIGEM}).status_code == 202
    with ctx.app.state.fabrica() as db:
        sol = db.query(SolicitacaoTitular).one()
        dados = titulares.copia(db, ctx.app.state.cofre, sol)
    assert dados["pedidos"][0]["indicado_por"] == "Contabilidade Silva"

