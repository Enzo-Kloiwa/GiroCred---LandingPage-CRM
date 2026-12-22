"""SEO do site público: endereço canônico, Open Graph, dados estruturados, robots.txt e sitemap.xml.

Os arquivos HTML do site continuam simples (abrem até direto do disco). O servidor acrescenta no
<head> só o que depende do endereço público, que só ele conhece: o Google pede endereço completo no
canonical, na imagem de compartilhamento e no sitemap. O endereço vem de URL_PUBLICA (ou da primeira
origem permitida, em desenvolvimento).

Nada aqui menciona o CRM: robots.txt e sitemap.xml listam só páginas públicas.
"""
from __future__ import annotations

import hashlib
import html
import json
import re
from datetime import datetime, timezone
from pathlib import Path

NOME = "GiroCred"

# Páginas do sitemap, na ordem. "/" é a página inicial (index.html).
PAGINAS = ("/", "/scr.html", "/privacidade.html", "/termos.html", "/acessibilidade.html", "/meus-dados.html")

# Imagem que aparece quando alguém compartilha o link (WhatsApp, Facebook, LinkedIn): 1200 x 630.
IMAGEM = "/assets/img/og-girocred.png"
IMAGEM_LARGURA, IMAGEM_ALTURA = 1200, 630
IMAGEM_TEXTO = "GiroCred: crédito negado não precisa ser o ponto final. Empréstimo pessoal com análise responsável."
LOGO = "/assets/img/apple-touch-icon.png"          # PNG quadrado, como o Google pede para o logotipo

_TITULO = re.compile(r"<title>(.*?)</title>", re.S | re.I)
_DESCRICAO = re.compile(r'<meta\s+name="description"\s+content="([^"]*)"', re.I)

_cache: dict[tuple, tuple[bytes, str]] = {}


def _attr(texto: str) -> str:
    return html.escape(html.unescape(texto.strip()), quote=True)


def caminho_canonico(alvo: Path, pasta_site: Path) -> str:
    """index.html → "/", scr.html → "/scr.html", pasta/index.html → "/pasta/"."""
    relativo = alvo.relative_to(pasta_site).as_posix()
    if relativo == "index.html":
        return "/"
    if relativo.endswith("/index.html"):
        return "/" + relativo[: -len("index.html")]
    return "/" + relativo


def _dados_estruturados(base: str) -> str:
    dados = {
        "@context": "https://schema.org",
        "@graph": [
            {"@type": "Organization", "@id": f"{base}/#organizacao", "name": NOME, "url": f"{base}/",
             "logo": f"{base}{LOGO}"},
            {"@type": "WebSite", "@id": f"{base}/#site", "name": NOME, "url": f"{base}/", "inLanguage": "pt-BR",
             "publisher": {"@id": f"{base}/#organizacao"}},
        ],
    }
    texto = json.dumps(dados, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    return f'<script type="application/ld+json">{texto}</script>'


def cabecalho(documento: str, base: str, canonico: str) -> str:
    """Bloco que entra antes de </head>: canonical, Open Graph, cartão do X/Twitter e, na página inicial,
    os dados estruturados da organização. Título e descrição vêm da própria página."""
    url = _attr(base + canonico)
    linhas = [f'<link rel="canonical" href="{url}">', f'<meta property="og:url" content="{url}">']
    if 'property="og:title"' not in documento:
        titulo = _TITULO.search(documento)
        descricao = _DESCRICAO.search(documento)
        linhas += ['<meta property="og:type" content="website">', '<meta property="og:locale" content="pt_BR">']
        if titulo:
            linhas.append(f'<meta property="og:title" content="{_attr(titulo.group(1))}">')
        if descricao:
            linhas.append(f'<meta property="og:description" content="{_attr(descricao.group(1))}">')
    linhas += [
        f'<meta property="og:site_name" content="{NOME}">',
        f'<meta property="og:image" content="{_attr(base + IMAGEM)}">',
        f'<meta property="og:image:width" content="{IMAGEM_LARGURA}">',
        f'<meta property="og:image:height" content="{IMAGEM_ALTURA}">',
        f'<meta property="og:image:alt" content="{_attr(IMAGEM_TEXTO)}">',
        '<meta name="twitter:card" content="summary_large_image">',
    ]
    if canonico == "/":
        linhas.append(_dados_estruturados(base))
    return "\n  ".join(linhas)


def pagina(alvo: Path, pasta_site: Path, base: str) -> tuple[bytes, str]:
    """HTML da página com o bloco de SEO e a ETag dele. Guardado em memória até o arquivo mudar."""
    info = alvo.stat()
    chave = (str(alvo), info.st_mtime_ns, info.st_size, base)
    pronto = _cache.get(chave)
    if pronto is None:
        documento = alvo.read_text(encoding="utf-8")
        if "</head>" in documento:
            bloco = cabecalho(documento, base, caminho_canonico(alvo, pasta_site))
            documento = documento.replace("</head>", f"  {bloco}\n</head>", 1)
        corpo = documento.encode("utf-8")
        pronto = (corpo, '"' + hashlib.sha256(corpo).hexdigest()[:32] + '"')
        if len(_cache) > 64:
            _cache.clear()
        _cache[chave] = pronto
    return pronto


def robots(base: str) -> str:
    return f"User-agent: *\nDisallow: /api/\n\nSitemap: {base}/sitemap.xml\n"


def sitemap(base: str, pasta_site: Path) -> str:
    linhas = ['<?xml version="1.0" encoding="UTF-8"?>',
              '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">']
    for caminho in PAGINAS:
        arquivo = pasta_site / ("index.html" if caminho == "/" else caminho.lstrip("/"))
        if not arquivo.is_file():
            continue
        linha = f"  <url><loc>{html.escape(base + caminho)}</loc>"
        quando = datetime.fromtimestamp(arquivo.stat().st_mtime, tz=timezone.utc)
        if quando.year >= 2020:          # data de arquivo vinda de pacote (1980) não serve de "última mudança"
            linha += f"<lastmod>{quando.date().isoformat()}</lastmod>"
        linhas.append(linha + "</url>")
    linhas.append("</urlset>")
    return "\n".join(linhas) + "\n"
