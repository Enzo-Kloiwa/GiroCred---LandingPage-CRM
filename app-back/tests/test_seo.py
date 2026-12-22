"""SEO do site público: canonical, Open Graph, dados estruturados, robots.txt, sitemap.xml e cache na borda."""
import json
import re
import xml.etree.ElementTree as ET

from conftest import ADMIN_PATH, montar

BASE = "https://girocred.com.br"
SITEMAP_NS = {"s": "http://www.sitemaps.org/schemas/sitemap/0.9"}


def test_robots_e_sitemap_com_endereco_completo_e_sem_o_crm(tmp_path):
    ctx = montar(tmp_path, url_publica=BASE)
    robots = ctx.cliente.get("/robots.txt")
    assert robots.status_code == 200 and robots.headers["content-type"].startswith("text/plain")
    assert f"Sitemap: {BASE}/sitemap.xml" in robots.text and "Disallow: /api/" in robots.text
    mapa = ctx.cliente.get("/sitemap.xml")
    assert mapa.status_code == 200 and "xml" in mapa.headers["content-type"]
    enderecos = [e.text for e in ET.fromstring(mapa.content).findall("s:url/s:loc", SITEMAP_NS)]
    assert enderecos[0] == BASE + "/" and len(enderecos) == 6
    assert {BASE + "/scr.html", BASE + "/privacidade.html", BASE + "/meus-dados.html"} <= set(enderecos)
    for texto in (robots.text, mapa.text):           # o caminho secreto do CRM nunca aparece
        assert ADMIN_PATH.strip("/") not in texto and "admin" not in texto.lower()
    assert ctx.cliente.head("/robots.txt").status_code == 200


def test_paginas_tem_canonical_open_graph_e_dados_estruturados(tmp_path):
    ctx = montar(tmp_path, url_publica=BASE)
    inicio = ctx.cliente.get("/").text
    assert f'<link rel="canonical" href="{BASE}/">' in inicio
    assert f'<meta property="og:image" content="{BASE}/assets/img/og-girocred.png">' in inicio
    assert '<meta name="twitter:card" content="summary_large_image">' in inicio
    assert inicio.count('property="og:title"') == 1          # não repete o que a página já tem
    bloco = re.search(r'<script type="application/ld\+json">(.*?)</script>', inicio, re.S).group(1)
    grafo = json.loads(bloco)["@graph"]
    assert {item["@type"] for item in grafo} == {"Organization", "WebSite"}
    assert all(item["url"] == BASE + "/" for item in grafo)
    # Variações da página inicial (inclusive a que vem do link de parceiro) apontam para o mesmo endereço.
    for variacao in ("/index.html", "/?parceiro=ABCD2345"):
        assert f'<link rel="canonical" href="{BASE}/">' in ctx.cliente.get(variacao).text, variacao
    scr = ctx.cliente.get("/scr.html").text
    assert f'<link rel="canonical" href="{BASE}/scr.html">' in scr
    assert '<meta property="og:title" content="O que é o SCR do Banco Central | GiroCred">' in scr
    assert "application/ld+json" not in scr                   # dados da organização só na página inicial
    imagem = ctx.cliente.get("/assets/img/og-girocred.png")
    assert imagem.status_code == 200 and imagem.headers["content-type"] == "image/png"


def test_sem_url_publica_usa_a_origem_do_site(ctx):
    pagina = ctx.cliente.get("/termos.html").text
    assert '<link rel="canonical" href="http://testserver/termos.html">' in pagina


def test_pagina_responde_304_e_arquivos_ficam_no_cache_da_borda(tmp_path):
    ctx = montar(tmp_path, url_publica=BASE)
    pagina = ctx.cliente.get("/")
    assert pagina.headers["cache-control"] == "no-cache" and pagina.headers["etag"]
    assert ctx.cliente.get("/", headers={"If-None-Match": pagina.headers["etag"]}).status_code == 304
    assert "vercel-cdn-cache-control" not in pagina.headers      # página conta visitas: sempre vai ao servidor
    css = ctx.cliente.get("/assets/css/styles.css")
    assert css.headers["cache-control"] == "no-cache"             # o navegador confere a cada visita
    assert css.headers["vercel-cdn-cache-control"] == "max-age=31536000"


def test_site_de_teste_nao_guarda_arquivos_na_borda(tmp_path):
    ctx = montar(tmp_path, url_publica=BASE, senha_teste="senha-do-teste-123")
    ctx.cliente.auth = ("teste", "senha-do-teste-123")
    css = ctx.cliente.get("/assets/css/styles.css")
    assert css.status_code == 200 and "vercel-cdn-cache-control" not in css.headers
    assert ctx.cliente.get("/robots.txt", auth=None).status_code == 401
