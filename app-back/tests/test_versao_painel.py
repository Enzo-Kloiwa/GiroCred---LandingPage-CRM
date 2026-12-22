"""O CRM sai sempre de uma versão só, mesmo se a pasta mudar com o servidor ligado.

Antes, o HTML do painel era lido na partida e o JS a cada pedido. Copiar uma atualização sem reiniciar
o servidor misturava o HTML antigo com o JS novo: o script parava antes de buscar os pedidos e o CRM
abria vazio. Agora tudo vem da partida e o CRM avisa que falta reiniciar.
"""
import os
import shutil

import pytest

import app.main as main
from conftest import ADMIN_PATH, entrar, montar

AVISO = 'class="aviso-versao"'


@pytest.fixture
def painel_copiado(tmp_path, monkeypatch):
    """Cópia do painel numa pasta temporária, para o teste poder mexer nos arquivos."""
    pasta = tmp_path / "admin_ui"
    shutil.copytree(main.PASTA_ADMIN_UI, pasta)
    monkeypatch.setattr(main, "PASTA_ADMIN_UI", pasta)
    return pasta


def _abrir(tmp_path, **mudancas):
    ctx = montar(tmp_path, **mudancas)
    assert entrar(ctx).status_code == 204
    return ctx


def test_pasta_atualizada_com_servidor_ligado_nao_mistura_versoes(tmp_path, painel_copiado):
    ctx = _abrir(tmp_path)
    js_da_partida = (painel_copiado / "crm.js").read_bytes()
    css_da_partida = (painel_copiado / "admin.css").read_bytes()

    (painel_copiado / "crm.js").write_text("throw new Error('versão nova');", encoding="utf-8")
    (painel_copiado / "admin.css").write_text("body { display: none; }", encoding="utf-8")
    (painel_copiado / "crm.html").write_text("<!DOCTYPE html><title>nova</title>", encoding="utf-8")

    assert ctx.cliente.get(ADMIN_PATH + "/static/crm.js").content == js_da_partida
    assert ctx.cliente.get(ADMIN_PATH + "/static/admin.css").content == css_da_partida
    pagina = ctx.cliente.get(ADMIN_PATH + "/").text
    assert "data-nc-abrir" in pagina          # o HTML que combina com o JS servido
    assert AVISO in pagina                     # e o aviso de que falta reiniciar
    assert "py -m app" in pagina
    assert "{{" not in pagina


def test_sem_atualizacao_nao_ha_aviso_nem_quando_o_arquivo_e_regravado_igual(tmp_path, painel_copiado):
    ctx = _abrir(tmp_path)
    pagina = ctx.cliente.get(ADMIN_PATH + "/").text
    assert AVISO not in pagina
    assert "{{" not in pagina

    arquivo = painel_copiado / "crm.js"
    arquivo.write_bytes(arquivo.read_bytes())          # mesmo conteúdo, data nova
    depois = os.stat(arquivo).st_mtime + 60
    os.utime(arquivo, (depois, depois))
    assert AVISO not in ctx.cliente.get(ADMIN_PATH + "/").text

    arquivo.write_bytes(arquivo.read_bytes() + b"\n// mudou\n")
    assert AVISO in ctx.cliente.get(ADMIN_PATH + "/").text


def test_na_vercel_nao_ha_vigia(tmp_path, painel_copiado):
    ctx = _abrir(tmp_path, na_vercel=True)
    (painel_copiado / "crm.js").write_text("// outra versão", encoding="utf-8")
    pagina = ctx.cliente.get(ADMIN_PATH + "/").text
    assert AVISO not in pagina
    assert "{{" not in pagina
