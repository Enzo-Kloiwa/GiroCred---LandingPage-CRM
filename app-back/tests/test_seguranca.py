"""Testes de segurança: cada teste é uma forma de tentar entrar no CRM sem permissão."""
import re
from datetime import timedelta

import pyotp
import pytest
from sqlalchemy import text

from app.db import Admin, Auditoria, Lead, Sessao, agora
from app.paginas import PAGINA_404
from conftest import (ADMIN_PATH, ORIGEM, RAIZ, SENHA, UA, csrf, entrar, enviar_cotacao,
                      montar, preparar_totp)

ROTAS_ADIVINHAVEIS = [
    "/admin", "/admin/", "/Admin", "/ADMIN", "/admin/login", "/admin/index.html", "/admin.php",
    "/administrator", "/administrador", "/painel", "/crm", "/dashboard", "/login", "/entrar",
    "/wp-admin", "/wp-login.php", "/phpmyadmin", "/api/admin", "/api/leads", "/api/sessao",
    "/admin/api/leads", "/static/crm.js", "/crm.js", "/admin_ui/crm.js", "/admin_ui/crm.html",
    "/docs", "/redoc", "/openapi.json", "/docs/oauth2-redirect",
    "/.env", "/.git/config", "/.git/HEAD", "/app/main.py", "/app-back/.env",
    "/assets/../../app-back/.env", "/%2e%2e/%2e%2e/app-back/.env", "/assets/%2e%2e/%2e%2e/app/config.py",
    "/assets/..%2f..%2fapp-back%2f.env", "/assets/..%5c..%5capp-back%5c.env", "/..%5c..%5cetc%5cpasswd",
    "/dados/girocred.db", "/teste.db",
    ADMIN_PATH + "x", ADMIN_PATH.upper() + "/", ADMIN_PATH[:-1] + "/",
]


@pytest.mark.parametrize("rota", ROTAS_ADIVINHAVEIS)
def test_rotas_adivinhaveis_dao_o_mesmo_404(ctx, rota):
    r = ctx.cliente.get(rota)
    assert r.status_code == 404
    assert r.text == PAGINA_404


@pytest.mark.parametrize("metodo,rota", [
    ("POST", "/admin"), ("PUT", "/api/cotacao"), ("DELETE", "/"), ("OPTIONS", "/api/cotacao"),
    ("PATCH", ADMIN_PATH + "/api/leads"), ("GET", ADMIN_PATH + "/entrar"), ("TRACE", "/"),
])
def test_metodo_errado_nao_revela_rota(ctx, metodo, rota):
    r = ctx.cliente.request(metodo, rota)
    assert r.status_code == 404
    assert r.text == PAGINA_404


def test_crm_sem_sessao_mostra_so_o_login(ctx):
    r = ctx.cliente.get(ADMIN_PATH + "/")
    assert r.status_code == 200
    assert "Acesso restrito" in r.text
    assert "data-funil-linhas" not in r.text and "csrf-token" not in r.text
    for rota in ["/static/crm.js", "/static/graficos.js", "/api/sessao", "/api/leads", "/api/auditoria",
                 "/api/leads/00000000-0000-4000-8000-000000000000"]:
        r = ctx.cliente.get(ADMIN_PATH + rota)
        assert r.status_code == 404 and r.text == PAGINA_404, rota
    r = ctx.cliente.post(ADMIN_PATH + "/api/leads/00000000-0000-4000-8000-000000000000/status",
                         json={"status": "negado"}, headers={"Origin": ORIGEM})
    assert r.status_code == 404


def test_json_malformado_sem_sessao_continua_404(ctx):
    r = ctx.cliente.post(ADMIN_PATH + "/api/leads/x/status", content=b"{quebrado",
                         headers={"Content-Type": "application/json", "Origin": ORIGEM})
    assert r.status_code == 404 and r.text == PAGINA_404


def test_ip_fora_da_lista_nao_ve_nem_o_login(tmp_path):
    import ipaddress
    ctx = montar(tmp_path, admin_redes=(ipaddress.ip_network("10.0.0.0/8"),))
    assert ctx.cliente.get(ADMIN_PATH + "/").status_code == 404
    assert ctx.cliente.post(ADMIN_PATH + "/entrar", json={}, headers={"Origin": ORIGEM}).status_code == 404


def test_dominio_do_painel(tmp_path):
    ctx = montar(tmp_path, admin_host="painel.girocred.com.br")
    assert ctx.cliente.get(ADMIN_PATH + "/").status_code == 404


def test_host_desconhecido_recusado(ctx):
    r = ctx.cliente.get("/", headers={"Host": "site-falso.com"})
    assert r.status_code == 400


def test_login_errado_mensagem_generica_e_sem_cookie(ctx):
    for usuario, senha in [("enzo.admin", "senha-errada-123"), ("nao.existe", SENHA)]:
        r = ctx.cliente.post(ADMIN_PATH + "/entrar", json={"usuario": usuario, "senha": senha, "codigo": "123456"},
                             headers={"Origin": ORIGEM})
        assert r.status_code == 401
        assert r.json() == {"erro": "Usuário, senha ou código inválidos."}
        assert "set-cookie" not in r.headers


def test_senha_certa_sem_2fa_nao_entra(ctx):
    preparar_totp(ctx, "enzo.admin")
    r = entrar(ctx, codigo="000000", resetar=False)
    assert r.status_code == 401


def test_login_completo_e_flags_do_cookie(ctx):
    r = entrar(ctx)
    assert r.status_code == 204
    cookie = r.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=strict" in cookie and "path=/" in cookie
    pagina = ctx.cliente.get(ADMIN_PATH + "/")
    assert "data-funil-linhas" in pagina.text and "csrf-token" in pagina.text
    assert ctx.cliente.get(ADMIN_PATH + "/static/crm.js").status_code == 200
    assert ctx.cliente.get(ADMIN_PATH + "/static/graficos.js").status_code == 200


def test_cookie_de_producao_exige_https(tmp_path):
    ctx = montar(tmp_path, ambiente="production")
    r = entrar(ctx)
    assert r.status_code == 204
    cookie = r.headers["set-cookie"]
    assert cookie.startswith("__Host-gc_sessao=")
    assert "Secure" in cookie and "HttpOnly" in cookie
    assert ctx.cliente.get("/").headers["strict-transport-security"].startswith("max-age=63072000")


def test_codigo_2fa_nao_pode_ser_reusado(ctx):
    preparar_totp(ctx, "enzo.admin")
    codigo = pyotp.TOTP(ctx.segredos["enzo.admin"]).now()
    assert entrar(ctx, codigo=codigo, resetar=False).status_code == 204
    assert entrar(ctx, codigo=codigo, resetar=False).status_code == 401


def test_conta_bloqueia_apos_5_falhas(ctx):
    preparar_totp(ctx, "ana.analista")
    for _ in range(5):
        entrar(ctx, usuario="ana.analista", senha="errada-errada-1", resetar=False)
    with ctx.app.state.fabrica() as db:
        admin = db.query(Admin).filter_by(usuario="ana.analista").one()
        assert admin.bloqueado_ate is not None and admin.bloqueado_ate > agora()
        admin.ultimo_totp_passo = 0
        db.commit()
    r = entrar(ctx, usuario="ana.analista", resetar=False)   # senha e código certos
    assert r.status_code == 401


def test_limite_de_tentativas_por_ip(ctx):
    codigos = []
    for _ in range(10):
        codigos.append(ctx.cliente.post(ADMIN_PATH + "/entrar", json={"usuario": "x.y", "senha": "a", "codigo": "111111"},
                                        headers={"Origin": ORIGEM}).status_code)
    assert set(codigos) == {401}
    r = ctx.cliente.post(ADMIN_PATH + "/entrar", json={"usuario": "x.y", "senha": "a", "codigo": "111111"},
                         headers={"Origin": ORIGEM})
    assert r.status_code == 429


def test_login_de_outra_origem_recusado(ctx):
    r = entrar(ctx, origem="https://site-malicioso.com")
    assert r.status_code == 403


def test_csrf_obrigatorio(ctx):
    enviar_cotacao(ctx)
    entrar(ctx)
    token = csrf(ctx)
    lead_id = ctx.cliente.get(ADMIN_PATH + "/api/leads").json()["leads"][0]["id"]
    url = f"{ADMIN_PATH}/api/leads/{lead_id}/status"
    sem_token = ctx.cliente.post(url, json={"status": "em_analise"}, headers={"Origin": ORIGEM})
    origem_ruim = ctx.cliente.post(url, json={"status": "em_analise"},
                                   headers={"Origin": "https://site-malicioso.com", "X-CSRF-Token": token})
    sem_origem = ctx.cliente.post(url, json={"status": "em_analise"}, headers={"X-CSRF-Token": token})
    assert sem_token.status_code == origem_ruim.status_code == sem_origem.status_code == 403
    ok = ctx.cliente.post(url, json={"status": "em_analise"}, headers={"Origin": ORIGEM, "X-CSRF-Token": token})
    assert ok.status_code == 200 and ok.json()["status"] == "em_analise"


def test_sessao_roubada_em_outro_navegador_nao_serve(ctx):
    entrar(ctx)
    r = ctx.cliente.get(ADMIN_PATH + "/api/sessao", headers={"User-Agent": "curl/8.0"})
    assert r.status_code == 404
    assert ctx.cliente.get(ADMIN_PATH + "/api/sessao").status_code == 404  # a sessão foi derrubada


def test_sessao_expira_por_inatividade(ctx):
    entrar(ctx)
    assert ctx.cliente.get(ADMIN_PATH + "/api/sessao").status_code == 200
    with ctx.app.state.fabrica() as db:
        for s in db.query(Sessao).all():
            s.ultimo_uso_em = agora() - timedelta(minutes=21)
        db.commit()
    assert ctx.cliente.get(ADMIN_PATH + "/api/sessao").status_code == 404


def test_sair_invalida_no_servidor(ctx):
    entrar(ctx)
    token = csrf(ctx)
    cookie = ctx.cliente.cookies.get(ctx.cfg.nome_cookie)
    assert ctx.cliente.post(ADMIN_PATH + "/sair", headers={"Origin": ORIGEM, "X-CSRF-Token": token}).status_code == 204
    ctx.cliente.cookies.set(ctx.cfg.nome_cookie, cookie)   # reaproveitar cookie antigo
    assert ctx.cliente.get(ADMIN_PATH + "/api/sessao").status_code == 404


def test_cookie_inventado_nao_entra(ctx):
    ctx.cliente.cookies.set(ctx.cfg.nome_cookie, "a" * 43)
    assert ctx.cliente.get(ADMIN_PATH + "/api/leads").status_code == 404


def test_analista_nao_ve_auditoria_nem_exclui(ctx):
    enviar_cotacao(ctx)
    entrar(ctx, usuario="ana.analista")
    token = csrf(ctx)
    assert ctx.cliente.get(ADMIN_PATH + "/api/auditoria").status_code == 404
    lead = ctx.cliente.get(ADMIN_PATH + "/api/leads").json()["leads"][0]
    r = ctx.cliente.post(f"{ADMIN_PATH}/api/leads/{lead['id']}/excluir", json={"confirmacao": lead["protocolo"]},
                         headers={"Origin": ORIGEM, "X-CSRF-Token": token})
    assert r.status_code == 404


@pytest.mark.parametrize("lead_id", ["1", "1' OR '1'='1", "../../etc/passwd", "00000000-0000-4000-8000-000000000000",
                                     "%00", "<script>"])
def test_ids_invalidos_ou_alheios(ctx, lead_id):
    entrar(ctx)
    assert ctx.cliente.get(f"{ADMIN_PATH}/api/leads/{lead_id}").status_code == 404


def test_dados_pessoais_cifrados_no_banco(ctx):
    enviar_cotacao(ctx)
    with ctx.app.state.engine.connect() as conexao:     # leitura crua, sem a camada que decifra
        bruto = " ".join(str(c) for linha in conexao.execute(text("SELECT * FROM leads")) for c in linha)
    for texto in ["52998224725", "Maria Teste", "11987654321", "maria@exemplo.com.br", "1990-04-15"]:
        assert texto not in bruto


def test_xss_armazenado_nao_executa(ctx):
    r = enviar_cotacao(ctx, nome="Maria <script>alert(1)</script>")
    assert r.status_code == 422          # o nome só aceita letras
    for arquivo in ("crm.js", "graficos.js", "login.js"):
        codigo = (RAIZ / "admin_ui" / arquivo).read_text(encoding="utf-8")
        perigosos = re.findall(r"\.(?:inner|outer)HTML\s*[+]?=|insertAdjacentHTML\(|\beval\(|new Function\(|document\.write\(", codigo)
        assert perigosos == [], arquivo


def test_cabecalhos_de_seguranca(ctx):
    publica = ctx.cliente.get("/")
    assert "frame-ancestors 'none'" in publica.headers["content-security-policy"]
    assert "unsafe-inline" not in publica.headers["content-security-policy"]
    assert publica.headers["x-frame-options"] == "DENY"
    assert publica.headers["x-content-type-options"] == "nosniff"
    painel = ctx.cliente.get(ADMIN_PATH + "/")
    assert painel.headers["cache-control"] == "no-store"
    assert painel.headers["referrer-policy"] == "no-referrer"
    assert "noindex" in painel.headers["x-robots-tag"]
    assert "server" not in {k.lower() for k in painel.headers}


def test_auditoria_registra_e_detecta_adulteracao(ctx):
    enviar_cotacao(ctx)
    entrar(ctx)
    lead = ctx.cliente.get(ADMIN_PATH + "/api/leads").json()["leads"][0]
    ctx.cliente.get(f"{ADMIN_PATH}/api/leads/{lead['id']}")
    token = csrf(ctx)
    ctx.cliente.post(f"{ADMIN_PATH}/api/leads/{lead['id']}/revelar-cpf", headers={"Origin": ORIGEM, "X-CSRF-Token": token})
    dados = ctx.cliente.get(ADMIN_PATH + "/api/auditoria").json()
    acoes = {r["acao"] for r in dados["registros"]}
    assert {"login_ok", "listar_leads", "ver_lead", "revelar_cpf", "lead_recebido"} <= acoes
    assert dados["integra"] is True
    with ctx.app.state.fabrica() as db:
        alvo = db.query(Auditoria).filter_by(acao="revelar_cpf").one()
        alvo.usuario = "outra.pessoa"      # alguém tenta apagar o rastro
        db.commit()
    assert ctx.cliente.get(ADMIN_PATH + "/api/auditoria").json()["integra"] is False


def test_nada_de_dado_pessoal_na_auditoria(ctx):
    enviar_cotacao(ctx)
    with ctx.app.state.fabrica() as db:
        texto = " ".join(f"{a.usuario} {a.acao} {a.detalhe}" for a in db.query(Auditoria).all())
    assert "52998224725" not in texto and "Maria" not in texto


# ------------------------------------------- checagem automática de novidades do CRM

VERSAO = ADMIN_PATH + "/api/leads/versao"


def test_versao_do_quadro_exige_sessao_e_da_o_mesmo_404(ctx):
    resposta = ctx.cliente.get(VERSAO)
    assert resposta.status_code == 404 and resposta.text == PAGINA_404


def test_versao_muda_com_pedido_novo_e_nao_tem_dado_pessoal(ctx):
    assert entrar(ctx).status_code == 204
    antes = ctx.cliente.get(VERSAO).json()
    assert set(antes) == {"versao"}                       # nada além do identificador
    assert ctx.cliente.get(ADMIN_PATH + "/api/leads").json()["versao"] == antes["versao"]
    assert enviar_cotacao(ctx).status_code == 201
    depois = ctx.cliente.get(VERSAO).json()["versao"]
    assert depois != antes["versao"]
    assert "Maria" not in ctx.cliente.get(VERSAO).text


def test_versao_nao_audita_nao_registra_acesso_e_nao_renova_sessao(ctx):
    assert entrar(ctx).status_code == 204
    with ctx.app.state.fabrica() as db:
        sessao = db.query(Sessao).one()
        parado = agora() - timedelta(minutes=10)
        sessao.ultimo_uso_em = parado
        db.commit()
        auditoria_antes = db.query(Auditoria).count()
        acessos_antes = db.execute(text("select count(*) from registros_acesso")).scalar()
    for _ in range(3):
        assert ctx.cliente.get(VERSAO).status_code == 200
    with ctx.app.state.fabrica() as db:
        assert db.query(Auditoria).count() == auditoria_antes
        assert db.execute(text("select count(*) from registros_acesso")).scalar() == acessos_antes
        # Quem deixa o CRM aberto e sai de perto continua caindo por inatividade.
        assert abs((db.query(Sessao).one().ultimo_uso_em - parado).total_seconds()) < 1


def test_versao_nao_e_confundida_com_id_de_pedido(ctx):
    assert entrar(ctx).status_code == 204
    resposta = ctx.cliente.get(VERSAO)
    assert resposta.status_code == 200 and "versao" in resposta.json()


# ------------------------------------------------- instalação como aplicativo

def test_manifesto_e_icones_do_aplicativo(ctx):
    manifesto = ctx.cliente.get(ADMIN_PATH + "/static/manifest.webmanifest")
    assert manifesto.status_code == 200
    assert manifesto.headers["content-type"].startswith("application/manifest+json")
    dados = manifesto.json()
    assert dados["start_url"] == "../" and dados["display"] == "standalone"
    assert ADMIN_PATH.strip("/") not in manifesto.text     # o arquivo não carrega o caminho secreto
    for icone in dados["icons"]:
        r = ctx.cliente.get(ADMIN_PATH + "/static/" + icone["src"])
        assert r.status_code == 200 and r.headers["content-type"] == "image/png"
    csp = ctx.cliente.get(ADMIN_PATH + "/").headers["content-security-policy"]
    assert "manifest-src 'self'" in csp and "default-src 'none'" in csp


def test_manifesto_nao_existe_fora_do_caminho_secreto(ctx):
    for rota in ("/manifest.webmanifest", "/static/manifest.webmanifest", "/admin/static/manifest.webmanifest"):
        r = ctx.cliente.get(rota)
        assert r.status_code == 404 and r.text == PAGINA_404, rota


# ------------------------------------------------------------- publicação na Vercel

def test_limpeza_diaria_so_com_o_segredo_do_cron(tmp_path):
    segredo = "s" * 40
    ctx = montar(tmp_path, cron_secret=segredo)
    for cabecalho in ({}, {"Authorization": "Bearer errado"}, {"Authorization": segredo}):
        r = ctx.cliente.get("/api/tarefas/expurgo", headers=cabecalho)
        assert r.status_code == 404 and r.text == PAGINA_404, cabecalho
    r = ctx.cliente.get("/api/tarefas/expurgo", headers={"Authorization": f"Bearer {segredo}"})
    assert r.status_code == 200 and r.json()["ok"] is True
    # Sem CRON_SECRET configurado, a rota nem existe para quem olha de fora.
    sem = montar(tmp_path / "sem", cron_secret=None)
    assert sem.cliente.get("/api/tarefas/expurgo", headers={"Authorization": "Bearer "}).status_code == 404


def test_limpeza_diaria_anonimiza_pedido_vencido(tmp_path):
    segredo = "c" * 40
    ctx = montar(tmp_path, cron_secret=segredo)
    assert enviar_cotacao(ctx).status_code == 201
    with ctx.app.state.fabrica() as db:
        lead = db.query(Lead).one()
        lead.retencao_ate = agora() - timedelta(days=1)
        db.commit()
    r = ctx.cliente.get("/api/tarefas/expurgo", headers={"Authorization": f"Bearer {segredo}"})
    assert r.json()["leads_anonimizados"] == 1
    with ctx.app.state.fabrica() as db:
        assert db.query(Lead).one().anonimizado_em is not None


def _errar_login(ctx, ip=None):
    cab = {"Origin": ORIGEM, **({"X-Forwarded-For": ip} if ip else {})}
    return ctx.cliente.post(ADMIN_PATH + "/entrar", headers=cab,
                            json={"usuario": "ninguem", "senha": "x", "codigo": "000000"})


def test_na_vercel_o_limite_e_por_visitante_real(tmp_path):
    ctx = montar(tmp_path, na_vercel=True)
    for _ in range(10):
        assert _errar_login(ctx, "198.51.100.7").status_code == 401
    assert _errar_login(ctx, "198.51.100.7").status_code == 429       # o mesmo visitante é barrado
    assert _errar_login(ctx, "203.0.113.9").status_code == 401        # outro visitante segue normal


def test_fora_da_vercel_o_x_forwarded_for_e_ignorado(ctx):
    # Sem proxy confiável, trocar o cabeçalho não pode servir para fugir do limite.
    for i in range(10):
        _errar_login(ctx, f"198.51.100.{i}")
    assert _errar_login(ctx, "203.0.113.200").status_code == 429


def test_limitador_no_banco_vale_entre_instancias_e_nao_guarda_ip(tmp_path):
    from app.db import EventoLimite
    from app.seguranca import LimitadorBanco
    ctx = montar(tmp_path)
    a = LimitadorBanco(ctx.app.state.fabrica, ctx.app.state.cofre)     # duas "instâncias"
    b = LimitadorBanco(ctx.app.state.fabrica, ctx.app.state.cofre)
    assert a.permitir("login:ip:198.51.100.7", 2, 60) and b.permitir("login:ip:198.51.100.7", 2, 60)
    assert not a.permitir("login:ip:198.51.100.7", 2, 60)
    assert not b.permitir("login:ip:198.51.100.7", 2, 60)
    assert a.permitir("login:ip:203.0.113.9", 2, 60)
    with ctx.app.state.fabrica() as db:
        chaves = [e.chave for e in db.query(EventoLimite)]
        # janela vencida libera de novo
        for e in db.query(EventoLimite):
            e.em = agora() - timedelta(minutes=5)
        db.commit()
    assert all("198.51" not in c and "203.0" not in c and len(c) == 64 for c in chaves)
    assert a.permitir("login:ip:198.51.100.7", 2, 60)
