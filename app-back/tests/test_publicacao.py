"""Pasta de publicação para a Vercel e configuração de produção."""
import json
import os
import subprocess
import sys

import pytest

from app import config
from app.config import ConfigInvalida, normalizar_url_banco
from app.seguranca import gerar_chave_dados
from conftest import RAIZ


def test_url_do_neon_vira_driver_psycopg():
    assert normalizar_url_banco("postgres://u:s@h/db?sslmode=require") == "postgresql+psycopg://u:s@h/db?sslmode=require"
    assert normalizar_url_banco("postgresql://u@h/db") == "postgresql+psycopg://u@h/db"
    assert normalizar_url_banco("postgresql+psycopg://u@h/db") == "postgresql+psycopg://u@h/db"
    assert normalizar_url_banco("sqlite:///x.db") == "sqlite:///x.db"


def _ambiente_producao(monkeypatch, **extra):
    monkeypatch.setattr(config, "carregar_dotenv", lambda *_: None)
    valores = {
        "APP_ENV": "production", "ADMIN_PATH": "/Qa9-zW3xE7rT5yU1iO8pL2kJ", "CHAVE_INDICE": "i" * 48, "HOSTS_PERMITIDOS": "girocred.com.br", "ORIGENS_PERMITIDAS": "https://girocred.com.br",
        "DATABASE_URL": "postgres://u:s@ep-x-pooler.sa-east-1.aws.neon.tech/neondb?sslmode=require",
    }
    valores["CHAVE_DADOS"] = gerar_chave_dados()
    valores.update(extra)
    for chave in ("CRON_SECRET", "VERCEL", "CHAVE_DADOS_ANTIGAS", "ADMIN_IPS", "ADMIN_HOST", "PASTA_SITE"):
        monkeypatch.delenv(chave, raising=False)
    for chave, valor in valores.items():
        if valor is None:
            monkeypatch.delenv(chave, raising=False)
        else:
            monkeypatch.setenv(chave, valor)


def test_producao_na_vercel_exige_segredo_do_cron(monkeypatch):
    _ambiente_producao(monkeypatch, VERCEL="1")
    with pytest.raises(ConfigInvalida, match="CRON_SECRET"):
        config.carregar_config()
    _ambiente_producao(monkeypatch, VERCEL="1", CRON_SECRET="k" * 48)
    cfg = config.carregar_config()
    assert cfg.na_vercel and cfg.database_url.startswith("postgresql+psycopg://")


def test_producao_recusa_campos_por_preencher(monkeypatch):
    _ambiente_producao(monkeypatch, DATABASE_URL="PREENCHER")
    with pytest.raises(ConfigInvalida, match="Preencha"):
        config.carregar_config()
    _ambiente_producao(monkeypatch, HOSTS_PERMITIDOS="PREENCHER.com.br")
    with pytest.raises(ConfigInvalida, match="Preencha"):
        config.carregar_config()


def test_teto_por_cpf_nao_pode_ser_menor_que_o_limite(monkeypatch):
    _ambiente_producao(monkeypatch, LIMITE_COTACOES_CPF_DIA="5", LIMITE_COTACOES_CPF_TETO_DIA="4")
    with pytest.raises(ConfigInvalida, match="LIMITE_COTACOES_CPF_TETO_DIA"):
        config.carregar_config()


def _preparar(*args, cwd=RAIZ):
    return subprocess.run([sys.executable, "-m", "app.cli", "preparar-publicacao", *args],
                          cwd=cwd, capture_output=True, text=True, timeout=60)


def test_pasta_de_publicacao_completa_e_sem_segredos_de_desenvolvimento(tmp_path):
    destino = tmp_path / "publicacao"
    r = _preparar("--destino", str(destino))
    assert r.returncode == 0, r.stdout + r.stderr
    for nome in ("index.py", "vercel.json", "pyproject.toml", "requirements.txt", ".vercelignore",
                 ".python-version", ".env", "app/main.py", "admin_ui/crm.html", "site/index.html"):
        assert (destino / nome).exists(), nome
    assert not (destino / "tests").exists() and not (destino / "dados").exists()
    assert not list(destino.rglob("__pycache__"))
    vercel = json.loads((destino / "vercel.json").read_text(encoding="utf-8"))
    assert vercel["regions"] == ["gru1"]
    assert vercel["crons"][0]["path"] == "/api/tarefas/expurgo"
    ignorados = (destino / ".vercelignore").read_text(encoding="utf-8").splitlines()
    assert ".env" in ignorados and "dados/" in ignorados
    assert "psycopg" in (destino / "requirements.txt").read_text(encoding="utf-8")
    assert 'entrypoint = "index:app"' in (destino / "pyproject.toml").read_text(encoding="utf-8")
    env = (destino / ".env").read_text(encoding="utf-8")
    assert "APP_ENV=production" in env and "DATABASE_URL=PREENCHER" in env
    segredo = [l for l in env.splitlines() if l.startswith("CRON_SECRET=")][0].split("=", 1)[1]
    assert len(segredo) >= 32

    # Rodar de novo atualiza o código e mantém os segredos de produção.
    r2 = _preparar("--destino", str(destino))
    assert r2.returncode == 0 and (destino / ".env").read_text(encoding="utf-8") == env


def test_publicacao_recusa_destino_perigoso(tmp_path):
    alheia = tmp_path / "alheia"
    alheia.mkdir()
    (alheia / "importante.txt").write_text("não apague", encoding="utf-8")
    for destino in (alheia, RAIZ, RAIZ.parent, RAIZ / "app"):
        r = _preparar("--destino", str(destino))
        assert r.returncode == 1, destino
    assert (alheia / "importante.txt").exists() and (RAIZ / "app" / "main.py").exists()


def test_app_publicado_sobe_como_na_vercel(tmp_path):
    destino = tmp_path / "publicacao"
    assert _preparar("--destino", str(destino)).returncode == 0
    codigo = (
        "import os, sys; sys.path.insert(0, '.');"
        "from fastapi.testclient import TestClient;"
        "import index;"
        "c = TestClient(index.app);"
        "r = c.get('/', headers={'host': 'girocred.com.br'});"
        "print(r.status_code, 'superendividamento' in r.text, r.headers.get('strict-transport-security') is not None);"
        "print(c.get('/admin', headers={'host': 'girocred.com.br'}).status_code)"
    )
    env = {**{k: v for k, v in os.environ.items() if k not in ("PASTA_SITE",)},
           "APP_ENV": "production", "VERCEL": "1", "CRON_SECRET": "z" * 48,
           "ADMIN_PATH": "/Qa9-zW3xE7rT5yU1iO8pL2kJ", "CHAVE_DADOS": gerar_chave_dados(), "CHAVE_INDICE": "i" * 48,
           "HOSTS_PERMITIDOS": "girocred.com.br", "ORIGENS_PERMITIDAS": "https://girocred.com.br",
           "DATABASE_URL": os.environ.get("GIROCRED_TESTE_PG") or "postgresql://ninguem@127.0.0.1:1/nada"}
    (destino / ".env").unlink()          # simula a Vercel: só variáveis de ambiente
    r = subprocess.run([sys.executable, "-c", codigo], cwd=destino, env=env, capture_output=True, text=True, timeout=60)
    if not os.environ.get("GIROCRED_TESTE_PG"):
        pytest.skip("precisa de PostgreSQL (GIROCRED_TESTE_PG) para subir como em produção")
    assert r.returncode == 0, r.stderr[-800:]
    assert r.stdout.split() == ["200", "True", "True", "404"]


# ------------------------------------------------------------ site de teste com senha

def test_site_de_teste_pede_senha_em_tudo_menos_na_limpeza(tmp_path):
    from conftest import ADMIN_PATH, entrar, enviar_cotacao, montar
    senha = "senha-do-teste-123"
    segredo = "t" * 40
    ctx = montar(tmp_path, senha_teste=senha, cron_secret=segredo)
    for rota in ("/", "/privacidade.html", "/api/cotacao", ADMIN_PATH + "/", "/admin"):
        r = ctx.cliente.get(rota)
        assert r.status_code == 401, rota
        assert r.headers["www-authenticate"].startswith('Basic realm="GiroCred (teste)"')
        assert "content-security-policy" in r.headers and "Site em teste" in r.text
    errada = ctx.cliente.get("/", auth=("teste", "outra-senha-qualquer"))
    assert errada.status_code == 401
    # A limpeza diária passa sem a senha do site (tem o próprio segredo).
    assert ctx.cliente.get("/api/tarefas/expurgo", headers={"Authorization": f"Bearer {segredo}"}).status_code == 200

    ctx.cliente.auth = ("teste", senha)                      # o navegador reenvia sozinho
    inicio = ctx.cliente.get("/")
    assert inicio.status_code == 200 and inicio.headers["x-robots-tag"].startswith("noindex")
    assert enviar_cotacao(ctx).status_code == 201           # o formulário funciona
    assert entrar(ctx).status_code == 204                   # e o CRM também
    assert len(ctx.cliente.get(ADMIN_PATH + "/api/leads").json()["leads"]) == 1
    assert ctx.cliente.get("/admin").status_code == 404     # e o /admin continua inexistente


def test_sem_senha_de_teste_o_site_e_publico(ctx):
    r = ctx.cliente.get("/")
    assert r.status_code == 200 and "x-robots-tag" not in r.headers


def test_senha_de_teste_curta_e_recusada(monkeypatch):
    _ambiente_producao(monkeypatch, SENHA_TESTE="curta")
    with pytest.raises(ConfigInvalida, match="SENHA_TESTE"):
        config.carregar_config()
