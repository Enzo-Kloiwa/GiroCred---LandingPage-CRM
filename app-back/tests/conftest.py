import os
import re
import sys
from pathlib import Path
from types import SimpleNamespace

import pyotp
import pytest
from fastapi.testclient import TestClient

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))

from app.config import Config  # noqa: E402
from app.db import Admin, Base, criar_engine  # noqa: E402
from app.main import criar_app  # noqa: E402
from app.seguranca import gerar_chave_dados, gerar_hash_senha, gerar_segredo_totp  # noqa: E402

ADMIN_PATH = "/k9Qm2-Xr7Tz4Lw8Np3Vb6Hd1"
ORIGEM = "http://testserver"
SENHA = "Senha-Forte-de-Teste-2026!"
UA = "Mozilla/5.0 (pytest) Navegador-de-Teste"
FRONT = RAIZ.parent / "app-front" / "public"

# Para rodar a suíte inteira contra PostgreSQL (como em produção):
#   GIROCRED_TESTE_PG=postgresql+psycopg://usuario@127.0.0.1:5432/banco_de_teste py -m pytest
# ATENÇÃO: cada teste APAGA todas as tabelas desse banco. Nunca aponte para o banco de produção.
BANCO_TESTE = os.environ.get("GIROCRED_TESTE_PG", "").strip()
_APPS_CRIADOS = []


def montar_config(tmp_path, **mudancas) -> Config:
    base = dict(
        ambiente="test",
        database_url=BANCO_TESTE or f"sqlite:///{(tmp_path / 'teste.db').as_posix()}",
        pasta_site=FRONT,
        admin_path=ADMIN_PATH,
        admin_redes=(),
        admin_host=None,
        hosts_permitidos=("testserver",),
        origens_permitidas=(ORIGEM,),
        chaves_dados=(gerar_chave_dados(),),
        chave_indice=b"indice-de-teste-" * 4,
        retencao_leads_dias=180,
        retencao_registros_dias=183,
        retencao_auditoria_dias=1825,
        sessao_inatividade_min=20,
        sessao_maxima_horas=8,
        limite_cotacoes_ip_hora=1000,
        limite_cotacoes_cpf_dia=3,
    )
    base.update(mudancas)
    return Config(**base)


def montar(tmp_path, **mudancas):
    cfg = montar_config(tmp_path, **mudancas)
    if BANCO_TESTE:
        engine = criar_engine(cfg.database_url)
        Base.metadata.drop_all(engine)
        engine.dispose()
    app = criar_app(cfg)
    _APPS_CRIADOS.append(app)
    segredos = {}
    with app.state.fabrica() as db:
        for usuario, papel in (("enzo.admin", "admin"), ("ana.analista", "analista")):
            segredo = gerar_segredo_totp()
            db.add(Admin(usuario=usuario, senha_hash=gerar_hash_senha(SENHA),
                         totp_enc=app.state.cofre.cifrar(segredo), papel=papel, ativo=True))
            segredos[usuario] = segredo
        db.commit()
    cliente = TestClient(app, raise_server_exceptions=False, headers={"User-Agent": UA})
    return SimpleNamespace(app=app, cliente=cliente, cfg=cfg, segredos=segredos)


@pytest.fixture(autouse=True)
def _liberar_conexoes():
    """Fecha as conexões de cada app criado no teste (no PostgreSQL elas acabariam)."""
    yield
    while _APPS_CRIADOS:
        _APPS_CRIADOS.pop().state.engine.dispose()


@pytest.fixture
def ctx(tmp_path):
    return montar(tmp_path)


def preparar_totp(ctx, usuario):
    """Zera o marcador anti-reuso para o código atual valer de novo no teste."""
    with ctx.app.state.fabrica() as db:
        admin = db.query(Admin).filter_by(usuario=usuario).one()
        admin.ultimo_totp_passo = 0
        admin.falhas = 0
        admin.bloqueado_ate = None
        db.commit()


def entrar(ctx, usuario="enzo.admin", senha=SENHA, codigo=None, origem=ORIGEM, resetar=True):
    if resetar:
        preparar_totp(ctx, usuario)
    codigo = codigo or pyotp.TOTP(ctx.segredos[usuario]).now()
    return ctx.cliente.post(ADMIN_PATH + "/entrar", json={"usuario": usuario, "senha": senha, "codigo": codigo},
                            headers={"Origin": origem})


def csrf(ctx) -> str:
    pagina = ctx.cliente.get(ADMIN_PATH + "/").text
    achado = re.search(r'name="csrf-token" content="([^"]+)"', pagina)
    assert achado, "página do CRM sem token CSRF (não autenticado?)"
    return achado.group(1)


def cpf_valido(base9: str) -> str:
    digitos = [int(c) for c in base9]
    for tamanho in (9, 10):
        soma = sum(digitos[i] * (tamanho + 1 - i) for i in range(tamanho))
        digitos.append((soma * 10) % 11 % 10)
    return "".join(map(str, digitos))


def payload(**mudancas):
    dados = {
        "valor": 3000, "parcelas": 12, "nome": "Maria Teste da Silva", "cpf": "52998224725",
        "data_nascimento": "1990-04-15", "celular": "11987654321", "email": "maria@exemplo.com.br",
        "faixa_renda": "1501-3000", "ocupacao": "autonomo", "autorizacao_scr": True,
        "declaracao_titular": True, "marketing_optin": False, "versao_textos": "cotacao-v1-2026-12",
    }
    dados.update(mudancas)
    return dados


def enviar_cotacao(ctx, origem=ORIGEM, **mudancas):
    return ctx.cliente.post("/api/cotacao", json=payload(**mudancas), headers={"Origin": origem})
