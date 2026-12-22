"""Aplicação GiroCred: landing pública + API de cotação + CRM protegido.

Camadas de defesa do CRM (detalhes em SECURITY.md):
 1. O CRM fica num caminho aleatório (ADMIN_PATH). /admin, /crm, /painel etc. dão 404.
 2. Opcional: só responde para IPs da lista ADMIN_IPS e/ou no domínio ADMIN_HOST.
 3. Sem sessão válida, toda rota do CRM (página, JS, API) devolve o mesmo 404 genérico.
 4. Login com senha (Argon2id) + código de 2 fatores (TOTP), limite por IP e bloqueio de conta.
 5. Sessão guardada no servidor, cookie HttpOnly/Secure/SameSite=Strict, expira por inatividade.
 6. Toda ação que altera dados exige token CSRF + cabeçalho Origin conferido.
 7. Dados pessoais cifrados no banco; tudo que é visto ou alterado vai para a auditoria.
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import html
import ipaddress
import logging
import time
from datetime import timedelta
from pathlib import Path

from fastapi import Depends, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response
from pydantic import ValidationError
from sqlalchemy.exc import IntegrityError
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException
from starlette.middleware.trustedhost import TrustedHostMiddleware

from . import auditoria, contatos, equipe, estatisticas, parceiros, seo, servicos, titulares
from .config import PAPEIS, PASTA_ADMIN_UI, Config, carregar_config
from .correio import Correio, mascarar_email
from .db import (Admin, Convite, Lead, Parceiro, RegistroAcesso, Sessao, SolicitacaoTitular, agora, criar_engine,
                 criar_fabrica_sessoes, criar_tabelas)
from .paginas import PAGINA_404, PAGINA_500, PAGINA_TESTE
from .seguranca import (Cofre, Limitador, LimitadorBanco, comparar, gerar_hash_senha, novo_token,
                        precisa_atualizar_hash, senha_confere, sha256, validar_totp)
from .validacao import (AberturaConvite, AceiteConvite, ConclusaoTitular, ConfirmacaoExclusao, Correcao, Cotacao,
                        LinkTitular, Login, MarcarContato, MudancaStatus, NovaNota, NovoContato, NovoConvite,
                        NovoParceiro, PedidoTitular, Redefinicao)

log = logging.getLogger("girocred")

TIPOS_PUBLICOS = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".svg": "image/svg+xml",
    ".woff2": "font/woff2",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".ico": "image/x-icon",
    ".txt": "text/plain; charset=utf-8",
    ".xml": "application/xml",
}

# Arquivos do painel: (arquivo, tipo, exige login)
LIMITE_AUDITORIA_PERIODO = 2000          # registros por consulta com período escolhido

ARQUIVOS_ADMIN = {
    "admin.css": ("admin.css", "text/css; charset=utf-8", False),
    "login.js": ("login.js", "text/javascript; charset=utf-8", False),
    "crm.js": ("crm.js", "text/javascript; charset=utf-8", True),
    "graficos.js": ("graficos.js", "text/javascript; charset=utf-8", True),
    # Tela do convite: aberta por quem ainda não tem conta.
    "convite.js": ("convite.js", "text/javascript; charset=utf-8", False),
    # Instalação como aplicativo (Edge/Chrome). Sem login: a tela de entrada também usa.
    "manifest.webmanifest": ("manifest.webmanifest", "application/manifest+json", False),
    "icone-192.png": ("icone-192.png", "image/png", False),
    "icone-512.png": ("icone-512.png", "image/png", False),
    "icone-mascara-512.png": ("icone-mascara-512.png", "image/png", False),
}

PASTA_CODIGO = Path(__file__).resolve().parent
EXTENSOES_CODIGO = (".py", ".html", ".js", ".css", ".webmanifest")
AVISO_VERSAO = ('<div class="aviso-versao" role="status">Há uma versão nova do sistema nesta pasta e o '
                'servidor ainda roda a anterior. Para usar a nova, reinicie: <kbd>Ctrl</kbd>+<kbd>C</kbd> '
                'na janela do servidor e depois <code>py -m app</code>.</div>')


class VigiaDoCodigo:
    """Percebe quando o código da pasta muda com o servidor ligado (atualização copiada sem reiniciar).

    O Python, o HTML, o JS e o CSS do painel valem desde a partida: o servidor só passa a usar a versão
    nova depois de reiniciado. A cada abertura do CRM, confere tamanho e data dos arquivos (barato) e só
    relê o conteúdo quando eles mudam, para não acusar atualização de um arquivo regravado igual.
    """

    def __init__(self) -> None:
        self._assinatura = self._assinar()
        self._conteudo = self._resumir()
        self._mudou = False

    @staticmethod
    def _arquivos() -> list[Path]:
        return sorted(p for pasta in (PASTA_CODIGO, PASTA_ADMIN_UI) for p in pasta.iterdir()
                      if p.suffix in EXTENSOES_CODIGO and p.is_file())

    def _assinar(self) -> tuple:
        itens = []
        for p in self._arquivos():
            st = p.stat()
            itens.append((str(p), st.st_size, st.st_mtime_ns))
        return tuple(itens)

    def _resumir(self) -> str:
        h = hashlib.sha256()
        for p in self._arquivos():
            h.update(str(p).encode() + b"\0" + p.read_bytes() + b"\0")
        return h.hexdigest()

    def mudou(self) -> bool:
        try:
            assinatura = self._assinar()
            if assinatura != self._assinatura:
                antes = self._mudou
                self._mudou = self._resumir() != self._conteudo
                self._assinatura = assinatura
                if self._mudou and not antes:
                    log.warning("O código na pasta mudou depois que o servidor ligou. Para usar a versão "
                                "nova, reinicie: Ctrl+C nesta janela e depois py -m app.")
        except OSError:
            pass    # arquivo sendo trocado neste instante: confere de novo na próxima abertura
        return self._mudou

CSP_PUBLICA = ("default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
               "font-src 'self'; connect-src 'self'; form-action 'self'; frame-ancestors 'none'; "
               "base-uri 'self'; object-src 'none'")
CSP_ADMIN = ("default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
             "font-src 'self'; connect-src 'self'; manifest-src 'self'; form-action 'self'; "
             "frame-ancestors 'none'; base-uri 'none'")

LIMITE_CORPO_COTACAO = 8 * 1024
LIMITE_CORPO_ADMIN = 8 * 1024

# Página "Seus dados". O limite por CPF + e-mail é o que vale para a mesma pessoa; o teto só por CPF
# é maior, para que envios feitos com o CPF de outra pessoa não bloqueiem o pedido do titular.
TITULAR_POR_IP_HORA = 5
TITULAR_POR_CPF_EMAIL_DIA = 3
TITULAR_POR_CPF_DIA = 10


class NaoEncontrado(HTTPException):
    def __init__(self) -> None:
        super().__init__(status_code=404)


def _json(dados, status: int = 200) -> JSONResponse:
    return JSONResponse(dados, status_code=status)


def _erro(mensagem: str, status: int) -> JSONResponse:
    return JSONResponse({"erro": mensagem}, status_code=status)


async def _ler_corpo(request: Request, limite: int) -> bytes | None:
    """Lê o corpo com teto de tamanho (evita estourar a memória com envios gigantes)."""
    tamanho = request.headers.get("content-length")
    if tamanho and (not tamanho.isdigit() or int(tamanho) > limite):
        return None
    partes, total = [], 0
    async for pedaco in request.stream():
        total += len(pedaco)
        if total > limite:
            return None
        partes.append(pedaco)
    return b"".join(partes)


def _e_json(request: Request) -> bool:
    return request.headers.get("content-type", "").split(";")[0].strip().lower() == "application/json"


def criar_app(cfg: Config | None = None) -> FastAPI:
    cfg = cfg or carregar_config()
    engine = criar_engine(cfg.database_url)
    if cfg.database_url.startswith("sqlite:///"):
        Path(cfg.database_url.removeprefix("sqlite:///")).parent.mkdir(parents=True, exist_ok=True)
    criar_tabelas(engine)
    fabrica = criar_fabrica_sessoes(engine)
    cofre = Cofre(cfg.chaves_dados, cfg.chave_indice)
    # SQLite = um processo só (desenvolvimento). Com PostgreSQL, os limites valem para todas as instâncias.
    limitador = Limitador() if cfg.database_url.startswith("sqlite") else LimitadorBanco(fabrica, cofre)
    P = cfg.admin_path

    # O painel inteiro (HTML, JS, CSS, ícones) é lido uma vez, na partida, como o Python. Assim o
    # servidor entrega sempre uma versão só, mesmo se a pasta for atualizada com ele ligado. Antes o HTML
    # vinha da partida e o JS do disco: a mistura quebrava o CRM até alguém reiniciar o servidor.
    login_html = (PASTA_ADMIN_UI / "login.html").read_text(encoding="utf-8")
    crm_html = (PASTA_ADMIN_UI / "crm.html").read_text(encoding="utf-8")
    convite_html = (PASTA_ADMIN_UI / "convite.html").read_text(encoding="utf-8")
    arquivos_admin = {nome: ((PASTA_ADMIN_UI / arquivo).read_bytes(), tipo, exige_login)
                      for nome, (arquivo, tipo, exige_login) in ARQUIVOS_ADMIN.items()}
    # Na Vercel os arquivos não mudam depois do deploy: não há o que vigiar.
    vigia = None if cfg.na_vercel else VigiaDoCodigo()
    pasta_site = cfg.pasta_site.resolve()
    correio = Correio(cfg)

    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, title="GiroCred")
    app.state.cfg, app.state.fabrica, app.state.cofre, app.state.limitador = cfg, fabrica, cofre, limitador
    app.state.engine = engine
    app.state.correio = correio
    # Tempo mínimo de resposta do formulário "Seus dados": a resposta não pode ficar mais rápida
    # ou mais lenta quando o CPF existe (envio de e-mail), senão o tempo revelaria quem pediu crédito.
    app.state.tempo_minimo_titular = 0.0 if cfg.ambiente == "test" else 3.0

    # ------------------------------------------------------------- utilidades

    def ip_cliente(request: Request) -> str:
        if cfg.na_vercel:
            # A Vercel reescreve o X-Forwarded-For e não repassa o valor enviado pelo visitante.
            encaminhado = request.headers.get("x-forwarded-for", "").split(",")[0].strip()
            if encaminhado:
                return encaminhado[:64]
        # Atrás de outro proxy, rode o uvicorn com --proxy-headers --forwarded-allow-ips=<IP do proxy>.
        return request.client.host if request.client else "desconhecido"

    ROTA_VERSAO = P + "/api/leads/versao"   # checagem automática do quadro, a cada 15 s

    def base_publica() -> str:
        """Endereço do site usado nos links de e-mail (nunca o Host enviado pelo visitante)."""
        return cfg.url_publica or cfg.origens_permitidas[0].rstrip("/")

    def base_crm() -> str:
        return f"https://{cfg.admin_host}" if cfg.admin_host else base_publica()

    def e_rota_admin(caminho: str) -> bool:
        return caminho == P or caminho.startswith(P + "/")

    def origem_ok(request: Request) -> bool:
        return request.headers.get("origin", "") in cfg.origens_permitidas

    def obter_db():
        db = fabrica()
        try:
            yield db
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    # ------------------------------------------------------- portão do admin

    def portao_admin(request: Request) -> None:
        """Antes de qualquer coisa do CRM: domínio e IP permitidos, senão 404."""
        if cfg.admin_host and request.headers.get("host", "").split(":")[0].lower() != cfg.admin_host:
            raise NaoEncontrado()
        if cfg.admin_redes:
            try:
                endereco = ipaddress.ip_address(ip_cliente(request))
            except ValueError:
                raise NaoEncontrado()
            if not any(endereco in rede for rede in cfg.admin_redes):
                raise NaoEncontrado()

    def carregar_sessao(request: Request, db, renovar: bool = True) -> tuple[Sessao, Admin] | None:
        token = request.cookies.get(cfg.nome_cookie, "")
        if not token or len(token) > 100:
            return None
        sessao = db.get(Sessao, sha256(token))
        if sessao is None:
            return None
        momento = agora()
        expirada = (sessao.expira_em <= momento or
                    momento - sessao.ultimo_uso_em > timedelta(minutes=cfg.sessao_inatividade_min))
        outro_navegador = not comparar(sessao.ua_hash, sha256(request.headers.get("user-agent", "")))
        admin = db.get(Admin, sessao.admin_id)
        if expirada or outro_navegador or admin is None or not admin.ativo:
            if outro_navegador and not expirada:
                auditoria.registrar(db, cofre, "sessao_recusada_navegador", admin=admin, ip=ip_cliente(request))
            db.delete(sessao)
            db.commit()
            return None
        # A checagem automática de novidades não conta como uso: quem deixa o CRM aberto e
        # sai de perto continua sendo desconectado por inatividade.
        if renovar and momento - sessao.ultimo_uso_em > timedelta(seconds=30):
            sessao.ultimo_uso_em = momento
            db.commit()
        return sessao, admin

    def exigir_sessao(request: Request, _p=Depends(portao_admin), db=Depends(obter_db)):
        achado = carregar_sessao(request, db)
        if achado is None:
            raise NaoEncontrado()
        request.state.sessao, request.state.admin = achado
        return achado

    def exigir_csrf(request: Request, ativa=Depends(exigir_sessao)):
        sessao, _admin = ativa
        if not origem_ok(request) or not comparar(request.headers.get("x-csrf-token", ""), sessao.csrf):
            raise HTTPException(status_code=403)
        return ativa

    def exigir_admin(ativa=Depends(exigir_sessao)):
        if ativa[1].papel != "admin":
            raise NaoEncontrado()
        return ativa

    def corpo(modelo):
        async def _ler(request: Request):
            if not _e_json(request):
                raise HTTPException(status_code=415)
            bruto = await _ler_corpo(request, LIMITE_CORPO_ADMIN)
            if bruto is None:
                raise HTTPException(status_code=413)
            try:
                return modelo.model_validate_json(bruto or b"{}")
            except ValidationError as exc:
                campos = sorted({str(e["loc"][0]) for e in exc.errors() if e.get("loc")})
                raise HTTPException(status_code=422, detail={"erro": "Dados inválidos.", "campos": campos})
        return _ler

    def recusa_publica(request: Request):
        """Formato e origem de uma rota pública, conferidos antes de qualquer contagem de limite.

        Assim, um pedido vindo de outro site, ou fora do formato, é recusado sem gastar a cota
        de quem usa o site de verdade. Devolve a resposta de erro, ou None se estiver tudo certo.
        """
        if not _e_json(request):
            return _erro("Envie os dados em JSON.", 415)
        if not origem_ok(request):
            return _erro("Requisição recusada.", 403)
        return None

    async def corpo_publico(request: Request, modelo, limite: int = 4096):
        """Lê e valida um JSON de rota pública. Devolve (dados, resposta_de_erro)."""
        recusa = recusa_publica(request)
        if recusa is not None:
            return None, recusa
        bruto = await _ler_corpo(request, limite)
        if bruto is None:
            return None, _erro("Conteúdo grande demais.", 413)
        try:
            return modelo.model_validate_json(bruto or b"{}"), None
        except ValidationError as exc:
            campos = sorted({str(e["loc"][0]) for e in exc.errors() if e.get("loc")})
            return None, _json({"erro": "Alguns dados não foram aceitos.", "campos": campos}, 422)

    def lead_ou_404(lead_id: str, db) -> Lead:
        lead = servicos.obter_lead(db, lead_id)
        if lead is None:
            raise NaoEncontrado()
        return lead

    # ---------------------------------------------------------- tratadores

    @app.exception_handler(HTTPException)
    async def _http(request: Request, exc: HTTPException):
        if exc.status_code in (404, 405):
            return HTMLResponse(PAGINA_404, status_code=404)
        if isinstance(exc.detail, dict):
            return JSONResponse(exc.detail, status_code=exc.status_code)
        mensagens = {403: "Requisição recusada.", 413: "Conteúdo grande demais.",
                     415: "Envie os dados em JSON.", 429: "Muitas tentativas. Aguarde e tente de novo."}
        return _erro(mensagens.get(exc.status_code, "Requisição inválida."), exc.status_code)

    @app.exception_handler(RequestValidationError)
    async def _validacao(request: Request, exc: RequestValidationError):
        return HTMLResponse(PAGINA_404, status_code=404)

    @app.exception_handler(Exception)
    async def _inesperado(request: Request, exc: Exception):
        log.error("Erro inesperado em %s %s: %s", request.method,
                  "[admin]" if e_rota_admin(request.url.path) else request.url.path, type(exc).__name__)
        return HTMLResponse(PAGINA_500, status_code=500)

    # ----------------------------------------------------------- middlewares

    # Site de teste (SENHA_TESTE): o site inteiro pede usuário e senha e não é indexado, para que
    # ninguém de fora mande dados reais a um ambiente de teste. Registrado antes do middleware de
    # cabeçalhos para que o 401 também saia com CSP, HSTS etc. A limpeza diária tem o próprio segredo.
    if cfg.senha_teste:
        credencial = "Basic " + base64.b64encode(f"teste:{cfg.senha_teste}".encode()).decode()

        @app.middleware("http")
        async def _portao_do_teste(request: Request, call_next):
            if request.url.path != "/api/tarefas/expurgo" and not comparar(
                    request.headers.get("authorization", ""), credencial):
                return HTMLResponse(PAGINA_TESTE, status_code=401, headers={
                    "WWW-Authenticate": 'Basic realm="GiroCred (teste)", charset="UTF-8"',
                    "Cache-Control": "no-store"})
            resposta = await call_next(request)
            resposta.headers["X-Robots-Tag"] = "noindex, nofollow, noarchive"
            return resposta

    @app.middleware("http")
    async def _cabecalhos_e_registro(request: Request, call_next):
        caminho = request.url.path
        admin = e_rota_admin(caminho)
        resposta = await call_next(request)
        h = resposta.headers
        h["X-Content-Type-Options"] = "nosniff"
        h["X-Frame-Options"] = "DENY"
        h["Cross-Origin-Opener-Policy"] = "same-origin"
        h["Cross-Origin-Resource-Policy"] = "same-origin"
        h["Permissions-Policy"] = "camera=(), microphone=(), geolocation=(), payment=(), usb=()"
        if cfg.producao:
            h["Strict-Transport-Security"] = "max-age=63072000; includeSubDomains; preload"
        if admin:
            h["Content-Security-Policy"] = CSP_ADMIN
            h["Referrer-Policy"] = "no-referrer"          # não vaza o caminho secreto
            h["Cache-Control"] = "no-store"
            h["X-Robots-Tag"] = "noindex, nofollow, noarchive"
        else:
            h["Content-Security-Policy"] = CSP_PUBLICA
            h["Referrer-Policy"] = "strict-origin-when-cross-origin"
            if caminho.startswith("/api/"):
                h["Cache-Control"] = "no-store"
        if (admin or caminho.startswith("/api/")) and caminho != ROTA_VERSAO:
            rota = ("[admin]" + caminho[len(P):]) if admin else caminho
            ip = ip_cliente(request)
            status = resposta.status_code

            def gravar():
                with fabrica() as db:
                    db.add(RegistroAcesso(ip_enc=cofre.cifrar(ip), metodo=request.method[:8],
                                          rota=rota[:120], status=status))
                    db.commit()
            try:
                await run_in_threadpool(gravar)
            except Exception:  # registro não pode derrubar a resposta
                log.warning("Falha ao gravar registro de acesso.")
        return resposta

    hosts = list(cfg.hosts_permitidos) + (["testserver"] if cfg.ambiente == "test" else [])
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=hosts)

    # ------------------------------------------------------- API pública

    # Rotina diária de retenção, chamada pelo Cron da Vercel com "Authorization: Bearer <CRON_SECRET>".
    # Sem o segredo certo, responde o mesmo 404 de qualquer endereço inexistente.
    @app.get("/api/tarefas/expurgo", include_in_schema=False)
    def tarefa_expurgo(request: Request, db=Depends(obter_db)):
        if not cfg.cron_secret or not comparar(request.headers.get("authorization", ""),
                                                f"Bearer {cfg.cron_secret}"):
            raise NaoEncontrado()
        resultado = servicos.expurgar(db, cofre, cfg)
        db.commit()
        return {"ok": True, **resultado}

    @app.post("/api/cotacao", include_in_schema=False)
    async def receber_cotacao(request: Request):
        if not _e_json(request):
            return _erro("Envie os dados em JSON.", 415)
        if not origem_ok(request):
            return _erro("Requisição recusada.", 403)
        ip = ip_cliente(request)
        bruto = await _ler_corpo(request, LIMITE_CORPO_COTACAO)
        if bruto is None:
            return _erro("Conteúdo grande demais.", 413)
        if not limitador.permitir(f"cotacao:ip:{ip}", cfg.limite_cotacoes_ip_hora, 3600):
            return _erro("Muitas tentativas em pouco tempo. Aguarde e tente de novo.", 429)
        try:
            dados = Cotacao.model_validate_json(bruto)
        except ValidationError as exc:
            campos = sorted({str(e["loc"][0]) for e in exc.errors() if e.get("loc")})
            return _json({"erro": "Alguns dados não foram aceitos.", "campos": campos}, 422)

        def salvar():
            with fabrica() as db:
                do_cpf, mesmo_email = servicos.cotacoes_recentes_do_cpf(db, cofre, cofre.indice(dados.cpf), dados.email)
                if mesmo_email >= cfg.limite_cotacoes_cpf_dia or do_cpf >= cfg.limite_cotacoes_cpf_teto_dia:
                    return None
                protocolo = servicos.criar_lead(db, cofre, cfg, dados, ip, request.headers.get("user-agent"))
                db.commit()
                return protocolo

        protocolo = await run_in_threadpool(salvar)
        if protocolo is None:
            return _erro("Já recebemos pedidos deste CPF hoje. Aguarde nosso contato.", 429)
        # Aviso por e-mail à equipe, depois de gravar. Falha no e-mail não perde o pedido.
        await run_in_threadpool(servicos.notificar_novo_pedido, correio, cfg, protocolo, dados.valor, dados.parcelas)
        return _json({"protocolo": protocolo}, 201)

    # -------------------------------------------- titular dos dados (LGPD)

    @app.post("/api/meus-dados", include_in_schema=False)
    async def pedido_titular(request: Request):
        inicio = time.monotonic()
        recusa = recusa_publica(request)
        if recusa is not None:
            return recusa
        ip = ip_cliente(request)
        if not limitador.permitir(f"titular:ip:{ip}", TITULAR_POR_IP_HORA, 3600):
            return _erro("Muitos pedidos em pouco tempo. Tente de novo mais tarde.", 429)
        dados, erro = await corpo_publico(request, PedidoTitular)
        if erro is not None:
            return erro
        par = cofre.indice(f"{dados.cpf}|{dados.email}")
        if not (limitador.permitir(f"titular:cpf-email:{par}", TITULAR_POR_CPF_EMAIL_DIA, 86400)
                and limitador.permitir(f"titular:cpf:{cofre.indice(dados.cpf)}", TITULAR_POR_CPF_DIA, 86400)):
            return _erro("Já recebemos pedidos para este CPF hoje. Confira seu e-mail.", 429)

        def processar():
            with fabrica() as db:
                titulares.receber(db, cofre, correio, cfg, dados, base_publica(), ip)

        await run_in_threadpool(processar)
        restante = app.state.tempo_minimo_titular - (time.monotonic() - inicio)
        if restante > 0:
            await asyncio.sleep(restante)
        return _json({"ok": True}, 202)

    @app.post("/api/meus-dados/abrir", include_in_schema=False)
    async def abrir_link_titular(request: Request):
        if recusa_publica(request) is not None:
            return _erro("Este link não vale mais. Peça um novo na página Seus dados.", 410)
        ip = ip_cliente(request)
        if not limitador.permitir(f"titular-link:ip:{ip}", 20, 3600):
            return _erro("Muitas tentativas. Tente de novo mais tarde.", 429)
        dados, erro = await corpo_publico(request, LinkTitular)
        if erro is not None:
            return _erro("Este link não vale mais. Peça um novo na página Seus dados.", 410)

        def processar():
            with fabrica() as db:
                return titulares.abrir(db, cofre, dados.token, ip)
        try:
            return _json(await run_in_threadpool(processar))
        except titulares.LinkInvalido:
            return _erro("Este link não vale mais. Peça um novo na página Seus dados.", 410)

    @app.post("/api/meus-dados/confirmar", include_in_schema=False)
    async def confirmar_titular(request: Request):
        if recusa_publica(request) is not None:
            return _erro("Este link não vale mais. Peça um novo na página Seus dados.", 410)
        ip = ip_cliente(request)
        if not limitador.permitir(f"titular-link:ip:{ip}", 20, 3600):
            return _erro("Muitas tentativas. Tente de novo mais tarde.", 429)
        dados, erro = await corpo_publico(request, LinkTitular)
        if erro is not None:
            return _erro("Este link não vale mais. Peça um novo na página Seus dados.", 410)

        def processar():
            with fabrica() as db:
                return titulares.confirmar_parar_ofertas(db, cofre, dados.token, ip)
        try:
            return _json(await run_in_threadpool(processar))
        except titulares.LinkInvalido:
            return _erro("Este link não vale mais. Peça um novo na página Seus dados.", 410)

    # ------------------------------------------------------------ SEO
    # robots.txt e sitemap.xml com o endereço público completo, como o Google pede. Só páginas públicas:
    # o CRM não aparece em nenhum dos dois.
    @app.api_route("/robots.txt", methods=["GET", "HEAD"], include_in_schema=False)
    def robots_txt():
        return Response(seo.robots(base_publica()), media_type="text/plain; charset=utf-8",
                        headers={"Cache-Control": "public, max-age=3600"})

    @app.api_route("/sitemap.xml", methods=["GET", "HEAD"], include_in_schema=False)
    def sitemap_xml():
        return Response(seo.sitemap(base_publica(), pasta_site), media_type="application/xml; charset=utf-8",
                        headers={"Cache-Control": "public, max-age=3600"})

    # ------------------------------------------------------ link de parceiro

    # O parceiro coloca <site>/p/<código> num botão. Quem clica cai no formulário de cotação com o
    # código no endereço; o site devolve o código junto com a cotação. Código desconhecido ou de
    # parceiro desativado: o visitante chega ao formulário do mesmo jeito, sem marcar nada.
    # O destino é fixo (nunca vem do visitante): não há como usar esta rota para mandar alguém
    # a outro site.
    @app.api_route("/p/{codigo}", methods=["GET", "HEAD"], include_in_schema=False)
    def link_parceiro(codigo: str, request: Request):
        destino = "/#cotacao"
        codigo = codigo.strip().lower()
        if parceiros.codigo_valido(codigo):
            with fabrica() as db:
                parceiro = parceiros.ativo_por_codigo(db, codigo)
                if parceiro is not None:
                    destino = f"/?parceiro={codigo}#cotacao"
                    ua = request.headers.get("user-agent", "")
                    ip = ip_cliente(request)
                    if (estatisticas.e_visita_de_pessoa(request.method, ua, request.headers)
                            and limitador.permitir(f"parceiro:ip:{ip}", parceiros.LIMITE_CLIQUES_IP_HORA, 3600)):
                        try:
                            parceiros.registrar_clique(db, parceiro.id, ip, ua)
                        except Exception:              # contagem nunca impede o visitante de chegar
                            db.rollback()
                            log.warning("Falha ao contar clique de parceiro.")
        return RedirectResponse(destino, status_code=302, headers={"Cache-Control": "no-store"})

    # ------------------------------------------------------------------ CRM

    def html_crm(sessao: Sessao, admin: Admin) -> str:
        aviso = AVISO_VERSAO if vigia is not None and vigia.mudou() else ""
        return (crm_html
                .replace("{{AVISO_VERSAO}}", aviso)
                .replace("{{CSRF}}", html.escape(sessao.csrf, quote=True))
                .replace("{{BASE}}", html.escape(P, quote=True))
                .replace("{{USUARIO}}", html.escape(admin.usuario, quote=True)))

    @app.get(P, include_in_schema=False, dependencies=[Depends(portao_admin)])
    def _raiz_sem_barra():
        return Response(status_code=307, headers={"Location": P + "/"})

    @app.get(P + "/", include_in_schema=False, dependencies=[Depends(portao_admin)])
    def painel(request: Request, db=Depends(obter_db)):
        achado = carregar_sessao(request, db)
        if achado is None:
            return HTMLResponse(login_html.replace("{{BASE}}", html.escape(P, quote=True)))
        sessao, admin = achado
        return HTMLResponse(html_crm(sessao, admin))

    @app.get(P + "/static/{nome}", include_in_schema=False, dependencies=[Depends(portao_admin)])
    def arquivo_admin(nome: str, request: Request, db=Depends(obter_db)):
        item = arquivos_admin.get(nome)
        if item is None:
            raise NaoEncontrado()
        corpo, tipo, exige_login = item
        if exige_login and carregar_sessao(request, db) is None:
            raise NaoEncontrado()
        return Response(corpo, media_type=tipo)

    @app.post(P + "/entrar", include_in_schema=False, dependencies=[Depends(portao_admin)])
    async def entrar(request: Request):
        ip = ip_cliente(request)
        if not _e_json(request) or not origem_ok(request):
            return _erro("Requisição recusada.", 403)
        if not limitador.permitir(f"login:ip:{ip}", 10, 900):
            await run_in_threadpool(_auditar, "login_limite_ip", None, ip)
            return _erro("Muitas tentativas. Aguarde 15 minutos.", 429)
        bruto = await _ler_corpo(request, 2048)
        try:
            dados = Login.model_validate_json(bruto or b"{}")
        except ValidationError:
            await run_in_threadpool(_auditar, "login_falha", None, ip)
            return _erro("Usuário, senha ou código inválidos.", 401)

        ua = request.headers.get("user-agent", "")
        token = await run_in_threadpool(_autenticar, dados, ip, ua)
        if token is None:
            return _erro("Usuário, senha ou código inválidos.", 401)
        resposta = Response(status_code=204)
        resposta.set_cookie(cfg.nome_cookie, token, max_age=cfg.sessao_maxima_horas * 3600,
                            httponly=True, secure=cfg.producao, samesite="strict", path="/")
        return resposta

    def _auditar(acao: str, usuario: str | None, ip: str) -> None:
        with fabrica() as db:
            auditoria.registrar(db, cofre, acao, usuario=usuario, ip=ip)
            db.commit()

    def _autenticar(dados: Login, ip: str, ua: str) -> str | None:
        with fabrica() as db:
            momento = agora()
            admin = db.query(Admin).filter(Admin.usuario == dados.usuario).one_or_none()
            senha_ok = senha_confere(admin.senha_hash if admin else None, dados.senha)
            bloqueado = bool(admin and admin.bloqueado_ate and admin.bloqueado_ate > momento)
            passo = None
            if admin and senha_ok and admin.ativo and not bloqueado:
                passo = validar_totp(cofre.decifrar(admin.totp_enc), dados.codigo, admin.ultimo_totp_passo)
            if admin is None or not admin.ativo or bloqueado or not senha_ok or passo is None:
                if admin is not None and admin.ativo and not bloqueado:
                    admin.falhas += 1
                    if admin.falhas >= 5:
                        minutos = 15 * 2 ** min(admin.falhas - 5, 6)
                        admin.bloqueado_ate = momento + timedelta(minutes=minutos)
                        auditoria.registrar(db, cofre, "conta_bloqueada", admin=admin, ip=ip,
                                            detalhe=f"{minutos} min")
                motivo = "bloqueada" if bloqueado else ("usuario_inexistente" if admin is None else "credenciais")
                auditoria.registrar(db, cofre, "login_falha", admin=admin if admin else None,
                                    usuario=None if admin else "(desconhecido)", ip=ip, detalhe=motivo)
                db.commit()
                return None

            admin.falhas = 0
            admin.bloqueado_ate = None
            admin.ultimo_totp_passo = passo
            admin.ultimo_login_em = momento
            if precisa_atualizar_hash(admin.senha_hash):
                admin.senha_hash = gerar_hash_senha(dados.senha)
            # Uma sessão por pessoa: entrar de novo derruba a sessão anterior.
            db.query(Sessao).filter(Sessao.admin_id == admin.id).delete()
            token = novo_token(32)
            db.add(Sessao(id=sha256(token), admin_id=admin.id, csrf=novo_token(32), criada_em=momento,
                          ultimo_uso_em=momento, expira_em=momento + timedelta(hours=cfg.sessao_maxima_horas),
                          ua_hash=sha256(ua), ip_enc=cofre.cifrar(ip)))
            auditoria.registrar(db, cofre, "login_ok", admin=admin, ip=ip)
            db.commit()
            return token

    @app.post(P + "/sair", include_in_schema=False)
    def sair(request: Request, ativa=Depends(exigir_csrf), db=Depends(obter_db)):
        sessao, admin = ativa
        db.delete(db.merge(sessao))
        auditoria.registrar(db, cofre, "logout", admin=admin, ip=ip_cliente(request))
        db.commit()
        resposta = Response(status_code=204)
        resposta.delete_cookie(cfg.nome_cookie, path="/", secure=cfg.producao, httponly=True, samesite="strict")
        return resposta

    @app.get(P + "/api/sessao", include_in_schema=False)
    def api_sessao(ativa=Depends(exigir_sessao), db=Depends(obter_db)):
        sessao, admin = ativa
        return {
            "usuario": admin.usuario,
            "papel": admin.papel,
            "papel_rotulo": PAPEIS.get(admin.papel, admin.papel),
            "expira_em": sessao.expira_em.isoformat(),
            "inatividade_min": cfg.sessao_inatividade_min,
            "site": base_publica(),
            "rotulos": servicos.rotulos(),
            "titulares_pendentes": titulares.pendentes(db),
            "email": {"modo": correio.modo, "ativo": correio.ativo,
                      "avisos_para": [mascarar_email(e) for e in cfg.emails_notificacao]},
        }

    @app.get(P + "/api/leads", include_in_schema=False)
    def api_leads(request: Request, ativa=Depends(exigir_sessao), db=Depends(obter_db)):
        versao = servicos.versao_quadro(db)
        leads = servicos.listar_leads(db, cofre)
        auditoria.registrar(db, cofre, "listar_leads", admin=ativa[1], ip=ip_cliente(request),
                            detalhe=f"{len(leads)} pedidos")
        db.commit()
        return {"leads": leads, "versao": versao}

    # Declarada antes de /leads/{lead_id}. Só diz SE o quadro mudou: sem dado pessoal, sem
    # auditoria, sem registro de acesso e sem renovar a sessão.
    @app.get(ROTA_VERSAO, include_in_schema=False)
    def api_leads_versao(request: Request, _p=Depends(portao_admin), db=Depends(obter_db)):
        if carregar_sessao(request, db, renovar=False) is None:
            raise NaoEncontrado()
        return {"versao": servicos.versao_quadro(db)}

    @app.get(P + "/api/leads/{lead_id}", include_in_schema=False)
    def api_lead(lead_id: str, request: Request, ativa=Depends(exigir_sessao), db=Depends(obter_db)):
        lead = lead_ou_404(lead_id, db)
        dados = servicos.detalhe_lead(db, cofre, lead)
        auditoria.registrar(db, cofre, "ver_lead", admin=ativa[1], protocolo=lead.protocolo, ip=ip_cliente(request))
        db.commit()
        return dados

    @app.post(P + "/api/leads/{lead_id}/revelar-cpf", include_in_schema=False)
    def api_revelar_cpf(lead_id: str, request: Request, ativa=Depends(exigir_csrf), db=Depends(obter_db)):
        lead = lead_ou_404(lead_id, db)
        cpf = servicos.cpf_completo(cofre, lead)
        auditoria.registrar(db, cofre, "revelar_cpf", admin=ativa[1], protocolo=lead.protocolo, ip=ip_cliente(request))
        db.commit()
        return {"cpf": cpf}

    @app.post(P + "/api/leads/{lead_id}/status", include_in_schema=False)
    def api_status(lead_id: str, request: Request, ativa=Depends(exigir_csrf),
                   dados: MudancaStatus = Depends(corpo(MudancaStatus)), db=Depends(obter_db)):
        lead = lead_ou_404(lead_id, db)
        try:
            servicos.mudar_status(db, cofre, cfg, lead, ativa[1], dados, ip_cliente(request))
        except servicos.RegraViolada as exc:
            db.rollback()
            return _erro(str(exc), 422)
        db.commit()
        return servicos.detalhe_lead(db, cofre, lead)

    @app.post(P + "/api/leads/{lead_id}/notas", include_in_schema=False)
    def api_nota(lead_id: str, request: Request, ativa=Depends(exigir_csrf),
                 dados: NovaNota = Depends(corpo(NovaNota)), db=Depends(obter_db)):
        lead = lead_ou_404(lead_id, db)
        servicos.adicionar_nota(db, cofre, lead, ativa[1], dados.texto, ip_cliente(request))
        db.commit()
        return servicos.detalhe_lead(db, cofre, lead)

    @app.post(P + "/api/leads/{lead_id}/corrigir", include_in_schema=False)
    def api_corrigir(lead_id: str, request: Request, ativa=Depends(exigir_csrf),
                     dados: Correcao = Depends(corpo(Correcao)), db=Depends(obter_db)):
        lead = lead_ou_404(lead_id, db)
        servicos.corrigir_dado(db, cofre, lead, ativa[1], dados.campo, dados.valor, ip_cliente(request))
        db.commit()
        return servicos.detalhe_lead(db, cofre, lead)

    @app.post(P + "/api/leads/{lead_id}/scr-consultado", include_in_schema=False)
    def api_scr(lead_id: str, request: Request, ativa=Depends(exigir_csrf), db=Depends(obter_db)):
        lead = lead_ou_404(lead_id, db)
        servicos.registrar_consulta_scr(db, cofre, lead, ativa[1], ip_cliente(request))
        db.commit()
        return servicos.detalhe_lead(db, cofre, lead)

    @app.post(P + "/api/leads/{lead_id}/excluir", include_in_schema=False)
    def api_excluir(lead_id: str, request: Request, _adm=Depends(exigir_admin), ativa=Depends(exigir_csrf),
                    dados: ConfirmacaoExclusao = Depends(corpo(ConfirmacaoExclusao)), db=Depends(obter_db)):
        lead = lead_ou_404(lead_id, db)
        if not comparar(dados.confirmacao.upper(), lead.protocolo):
            return _erro("Digite o protocolo do pedido para confirmar.", 422)
        servicos.anonimizar(db, cofre, lead, "pedido do titular", admin=ativa[1], ip=ip_cliente(request))
        db.commit()
        return Response(status_code=204)

    # ------------------------------------------------------ contatos e números

    @app.get(P + "/api/contatos", include_in_schema=False)
    def api_contatos(request: Request, ativa=Depends(exigir_sessao), db=Depends(obter_db)):
        lista = servicos.listar_contatos(db, cofre)
        manuais = sum(1 for c in lista if c["tipo"] == "manual")
        auditoria.registrar(db, cofre, "listar_contatos", admin=ativa[1], ip=ip_cliente(request),
                            detalhe=f"{len(lista) - manuais} pedidos, {manuais} cadastrados à mão")
        db.commit()
        return {"contatos": lista}

    def contato_ou_404(contato_id: str, db):
        contato = contatos.obter(db, contato_id)
        if contato is None:
            raise NaoEncontrado()
        return contato

    def usuarios_por_id(db) -> dict[int, str]:
        return {a.id: a.usuario for a in db.query(Admin).all()}

    # Contato cadastrado à mão (quem ligou, mandou mensagem ou foi atendido pessoalmente).
    # Qualquer pessoa da equipe cadastra; excluir é só para administrador, como nos pedidos.
    @app.post(P + "/api/contatos", include_in_schema=False)
    def api_criar_contato(request: Request, ativa=Depends(exigir_csrf),
                          dados: NovoContato = Depends(corpo(NovoContato)), db=Depends(obter_db)):
        try:
            contato = contatos.criar(db, cofre, cfg, ativa[1], dados, ip_cliente(request))
            db.commit()
        except contatos.CpfComPedido as exc:
            db.rollback()
            return _json({"erro": f"Esse CPF já tem um pedido ({exc.lead.protocolo}). Abra a ficha do pedido.",
                          "campos": ["cpf"], "lead_id": exc.lead.id, "protocolo": exc.lead.protocolo}, 409)
        except contatos.CpfJaCadastrado as exc:
            db.rollback()
            quando = exc.contato.criado_em.astimezone(estatisticas.FUSO_BRASILIA).strftime("%d/%m/%Y")
            return _json({"erro": f"Esse CPF já está nos contatos (cadastrado em {quando}).",
                          "campos": ["cpf"], "contato_id": exc.contato.id}, 409)
        except IntegrityError:                  # duas pessoas cadastrando o mesmo CPF ao mesmo tempo
            db.rollback()
            return _json({"erro": "Esse CPF já está nos contatos.", "campos": ["cpf"]}, 409)
        return _json(contatos.serializar(contato, cofre, usuarios_por_id(db)), 201)

    @app.post(P + "/api/contatos/{contato_id}/contatado", include_in_schema=False)
    def api_contato_contatado(contato_id: str, request: Request, ativa=Depends(exigir_csrf),
                              dados: MarcarContato = Depends(corpo(MarcarContato)), db=Depends(obter_db)):
        contato = contato_ou_404(contato_id, db)
        contatos.marcar_contatado(db, cofre, ativa[1], contato, dados.contatado, ip_cliente(request))
        db.commit()
        return contatos.serializar(contato, cofre, usuarios_por_id(db))

    @app.post(P + "/api/contatos/{contato_id}/excluir", include_in_schema=False)
    def api_excluir_contato(contato_id: str, request: Request, _adm=Depends(exigir_admin),
                            ativa=Depends(exigir_csrf), db=Depends(obter_db)):
        contato = contato_ou_404(contato_id, db)
        contatos.excluir(db, cofre, ativa[1], contato, "excluído pela equipe", ip_cliente(request))
        db.commit()
        return Response(status_code=204)

    @app.get(P + "/api/indicadores", include_in_schema=False)
    def api_indicadores(request: Request, _ativa=Depends(exigir_sessao), db=Depends(obter_db)):
        try:
            de, ate = estatisticas.periodo_da_consulta(request.query_params, 30)
        except estatisticas.PeriodoInvalido as e:
            return _erro(str(e), 422)
        return estatisticas.indicadores(db, de, ate)

    @app.get(P + "/api/relatorio", include_in_schema=False)
    def api_relatorio(request: Request, ativa=Depends(exigir_sessao), db=Depends(obter_db)):
        try:
            de, ate = estatisticas.periodo_da_consulta(request.query_params, exigir_datas=True)
        except estatisticas.PeriodoInvalido as e:
            return _erro(str(e), 422)
        dados = estatisticas.relatorio(db, de, ate)
        auditoria.registrar(db, cofre, "gerar_relatorio", admin=ativa[1], ip=ip_cliente(request),
                            detalhe=f"{de.isoformat()} a {ate.isoformat()}")
        db.commit()
        return {**dados, "gerado_por": ativa[1].usuario, "gerado_em": agora().isoformat()}

    # --------------------------------------------------------------- parceiros

    def parceiro_ou_404(parceiro_id: int, db) -> Parceiro:
        parceiro = db.get(Parceiro, parceiro_id)
        if parceiro is None:
            raise NaoEncontrado()
        return parceiro

    @app.get(P + "/api/parceiros", include_in_schema=False)
    def api_parceiros(request: Request, _ativa=Depends(exigir_admin), db=Depends(obter_db)):
        try:
            de, ate = estatisticas.periodo_da_consulta(request.query_params, 30, parceiros.PERIODOS)
        except estatisticas.PeriodoInvalido as e:
            return _erro(str(e), 422)
        return parceiros.numeros(db, de, ate, base_publica())

    @app.post(P + "/api/parceiros", include_in_schema=False)
    def api_criar_parceiro(request: Request, _adm=Depends(exigir_admin), ativa=Depends(exigir_csrf),
                           dados: NovoParceiro = Depends(corpo(NovoParceiro)), db=Depends(obter_db)):
        try:
            parceiro = parceiros.criar(db, cofre, ativa[1], dados.nome, ip_cliente(request))
        except parceiros.NomeRepetido:
            return _erro("Já existe um parceiro ativo com esse nome.", 409)
        db.commit()
        return _json(parceiros.serializar(parceiro, base_publica(), ativa[1].usuario), 201)

    @app.post(P + "/api/parceiros/{parceiro_id:int}/desativar", include_in_schema=False)
    def api_desativar_parceiro(parceiro_id: int, request: Request, _adm=Depends(exigir_admin),
                               ativa=Depends(exigir_csrf), db=Depends(obter_db)):
        parceiro = parceiro_ou_404(parceiro_id, db)
        parceiros.desativar(db, cofre, ativa[1], parceiro, ip_cliente(request))
        db.commit()
        return {"ok": True}

    @app.post(P + "/api/parceiros/{parceiro_id:int}/reativar", include_in_schema=False)
    def api_reativar_parceiro(parceiro_id: int, request: Request, _adm=Depends(exigir_admin),
                              ativa=Depends(exigir_csrf), db=Depends(obter_db)):
        parceiro = parceiro_ou_404(parceiro_id, db)
        try:
            parceiros.reativar(db, cofre, ativa[1], parceiro, ip_cliente(request))
        except parceiros.NomeRepetido:
            return _erro("Já existe outro parceiro ativo com esse nome.", 409)
        db.commit()
        return {"ok": True}

    # --------------------------------------------------------------- titulares

    @app.get(P + "/api/titulares", include_in_schema=False)
    def api_titulares(request: Request, ativa=Depends(exigir_sessao), db=Depends(obter_db)):
        lista = titulares.listar(db, cofre)
        auditoria.registrar(db, cofre, "ver_titulares", admin=ativa[1], ip=ip_cliente(request))
        db.commit()
        return {"solicitacoes": lista, "tipos": titulares.TIPOS, "estados": titulares.ESTADOS}

    @app.post(P + "/api/titulares/{sol_id}/concluir", include_in_schema=False)
    def api_titular_concluir(sol_id: str, request: Request, ativa=Depends(exigir_csrf),
                             dados: ConclusaoTitular = Depends(corpo(ConclusaoTitular)), db=Depends(obter_db)):
        sol = db.get(SolicitacaoTitular, sol_id[:36])
        if sol is None:
            raise NaoEncontrado()
        try:
            titulares.concluir(db, cofre, ativa[1], sol, dados.resposta, ip_cliente(request))
        except ValueError as exc:
            db.rollback()
            return _erro(str(exc), 422)
        db.commit()
        return {"ok": True}

    # ------------------------------------------------------------------ equipe

    @app.get(P + "/api/equipe", include_in_schema=False)
    def api_equipe(request: Request, ativa=Depends(exigir_admin), db=Depends(obter_db)):
        return {**equipe.listar(db, cofre), "validades": list(equipe.VALIDADES_HORAS),
                "eu": ativa[1].id, "email_ativo": correio.ativo}

    def _entregar_convite(convite: Convite, segredo: str, email: str | None, autor: Admin) -> dict:
        link = f"{base_crm()}{P}/convite#{segredo}"
        enviado = False
        if email:
            validade = convite.expira_em.astimezone(estatisticas.FUSO_BRASILIA).strftime("%d/%m/%Y às %H:%M")
            if convite.tipo == "novo":
                assunto = "Convite para o CRM do GiroCred"
                texto = (f"{autor.usuario} convidou você para o CRM do GiroCred como "
                         f"{PAPEIS.get(convite.papel, convite.papel)}.\n\nSeu usuário será: {convite.usuario}\n\n")
            else:
                assunto = "GiroCred: refaça sua senha e o código de 2 fatores"
                texto = f"{autor.usuario} liberou a troca da sua senha e do código de 2 fatores (usuário {convite.usuario}).\n\n"
            texto += (f"Abra o link até {validade} (horário de Brasília). Ele vale uma vez só:\n{link}\n\n"
                      "Você vai precisar do celular com um app autenticador (Google Authenticator, Microsoft "
                      "Authenticator ou similar).\n\nSe você não esperava este e-mail, ignore e avise quem convidou.\n")
            enviado = correio.enviar([email], assunto, texto)
        return {"id": convite.id, "link": link, "expira_em": convite.expira_em.isoformat(),
                "usuario": convite.usuario, "email_enviado": enviado}

    @app.post(P + "/api/convites", include_in_schema=False)
    def api_convidar(request: Request, _adm=Depends(exigir_admin), ativa=Depends(exigir_csrf),
                     dados: NovoConvite = Depends(corpo(NovoConvite)), db=Depends(obter_db)):
        try:
            convite, segredo = equipe.criar_convite(db, cofre, ativa[1], usuario=dados.usuario, papel=dados.papel,
                                                    validade_horas=dados.validade_horas, email=dados.email,
                                                    ip=ip_cliente(request))
        except equipe.RegraEquipe as exc:
            db.rollback()
            return _erro(str(exc), 422)
        db.commit()
        return _json(_entregar_convite(convite, segredo, dados.email, ativa[1]), 201)

    @app.post(P + "/api/convites/{convite_id}/cancelar", include_in_schema=False)
    def api_cancelar_convite(convite_id: str, request: Request, _adm=Depends(exigir_admin),
                             ativa=Depends(exigir_csrf), db=Depends(obter_db)):
        convite = db.get(Convite, convite_id[:36])
        if convite is None:
            raise NaoEncontrado()
        try:
            equipe.cancelar(db, cofre, ativa[1], convite, ip_cliente(request))
        except equipe.RegraEquipe as exc:
            db.rollback()
            return _erro(str(exc), 422)
        db.commit()
        return {"ok": True}

    def _alvo(admin_id: int, db) -> Admin:
        alvo = db.get(Admin, admin_id)
        if alvo is None:
            raise NaoEncontrado()
        return alvo

    @app.post(P + "/api/equipe/{admin_id:int}/desativar", include_in_schema=False)
    def api_desativar(admin_id: int, request: Request, _adm=Depends(exigir_admin), ativa=Depends(exigir_csrf),
                      db=Depends(obter_db)):
        try:
            equipe.desativar(db, cofre, ativa[1], _alvo(admin_id, db), ip_cliente(request))
        except equipe.RegraEquipe as exc:
            db.rollback()
            return _erro(str(exc), 422)
        db.commit()
        return {"ok": True}

    @app.post(P + "/api/equipe/{admin_id:int}/reativar", include_in_schema=False)
    def api_reativar(admin_id: int, request: Request, _adm=Depends(exigir_admin), ativa=Depends(exigir_csrf),
                     db=Depends(obter_db)):
        try:
            equipe.reativar(db, cofre, ativa[1], _alvo(admin_id, db), ip_cliente(request))
        except equipe.RegraEquipe as exc:
            db.rollback()
            return _erro(str(exc), 422)
        db.commit()
        return {"ok": True}

    @app.post(P + "/api/equipe/{admin_id:int}/redefinir", include_in_schema=False)
    def api_redefinir(admin_id: int, request: Request, _adm=Depends(exigir_admin), ativa=Depends(exigir_csrf),
                      dados: Redefinicao = Depends(corpo(Redefinicao)), db=Depends(obter_db)):
        alvo = _alvo(admin_id, db)
        try:
            convite, segredo = equipe.criar_convite(db, cofre, ativa[1], usuario=alvo.usuario, papel=alvo.papel,
                                                    validade_horas=dados.validade_horas, email=dados.email,
                                                    alvo=alvo, ip=ip_cliente(request))
        except equipe.RegraEquipe as exc:
            db.rollback()
            return _erro(str(exc), 422)
        db.commit()
        return _json(_entregar_convite(convite, segredo, dados.email, ativa[1]), 201)

    # ------------------------------------------- aceite do convite (sem conta)

    @app.get(P + "/convite", include_in_schema=False, dependencies=[Depends(portao_admin)])
    def pagina_convite():
        return HTMLResponse(convite_html.replace("{{BASE}}", html.escape(P, quote=True)))

    @app.post(P + "/convite/abrir", include_in_schema=False, dependencies=[Depends(portao_admin)])
    async def abrir_convite(request: Request):
        if recusa_publica(request) is not None:
            return _erro("Este convite não vale mais. Peça um novo a quem convidou você.", 410)
        ip = ip_cliente(request)
        if not limitador.permitir(f"convite:ip:{ip}", 30, 900):
            return _erro("Muitas tentativas. Aguarde 15 minutos.", 429)
        dados, erro = await corpo_publico(request, AberturaConvite, 1024)
        if erro is not None:
            return _erro("Este convite não vale mais. Peça um novo a quem convidou você.", 410)

        def processar():
            with fabrica() as db:
                convite = equipe.achar_pendente(db, dados.token)
                if convite is None:
                    return None
                tela = equipe.abrir(db, cofre, convite)
                db.commit()
                return tela
        tela = await run_in_threadpool(processar)
        if tela is None:
            return _erro("Este convite não vale mais. Peça um novo a quem convidou você.", 410)
        return _json(tela)

    @app.post(P + "/convite/aceitar", include_in_schema=False, dependencies=[Depends(portao_admin)])
    async def aceitar_convite(request: Request):
        if recusa_publica(request) is not None:
            return _erro("Confira a senha e o código de 6 números.", 422)
        ip = ip_cliente(request)
        if not limitador.permitir(f"convite:ip:{ip}", 30, 900):
            return _erro("Muitas tentativas. Aguarde 15 minutos.", 429)
        dados, erro = await corpo_publico(request, AceiteConvite, 2048)
        if erro is not None:
            return _erro("Confira a senha e o código de 6 números.", 422)

        def processar():
            with fabrica() as db:
                convite = equipe.achar_pendente(db, dados.token)
                if convite is None:
                    return 410, "Este convite não vale mais. Peça um novo a quem convidou você."
                try:
                    admin = equipe.aceitar(db, cofre, convite, dados.senha, dados.codigo, ip)
                except equipe.RegraEquipe as exc:
                    return 422, str(exc)
                db.commit()
                return 200, admin.usuario
        status, texto = await run_in_threadpool(processar)
        if status != 200:
            return _erro(texto, status)
        return _json({"usuario": texto})

    @app.get(P + "/api/auditoria", include_in_schema=False)
    def api_auditoria(request: Request, ativa=Depends(exigir_admin), db=Depends(obter_db)):
        from .db import Auditoria
        consulta = db.query(Auditoria)
        filtro = None
        if "de" in request.query_params or "ate" in request.query_params:
            try:
                de, ate = estatisticas.periodo_da_consulta(request.query_params, exigir_datas=True)
            except estatisticas.PeriodoInvalido as e:
                return _erro(str(e), 422)
            consulta = consulta.filter(Auditoria.em >= estatisticas.meia_noite(de),
                                       Auditoria.em < estatisticas.meia_noite(ate + timedelta(days=1)))
            filtro = {"de": de.isoformat(), "ate": ate.isoformat()}
        limite = LIMITE_AUDITORIA_PERIODO if filtro else 300
        linhas = consulta.order_by(Auditoria.id.desc()).limit(limite + 1).all()
        ok, quebra = auditoria.verificar_cadeia(db)
        auditoria.registrar(db, cofre, "ver_auditoria", admin=ativa[1], ip=ip_cliente(request),
                            detalhe=f"{filtro['de']} a {filtro['ate']}" if filtro else None)
        db.commit()
        return {
            "integra": ok,
            "quebra_em": quebra,
            "periodo": filtro,
            "mais": len(linhas) > limite,
            "registros": [{"em": l.em.isoformat(), "usuario": l.usuario, "acao": l.acao,
                           "protocolo": l.protocolo, "detalhe": l.detalhe} for l in linhas[:limite]],
        }

    # ------------------------------------------------- site público (estático)

    def resolver_publico(caminho: str) -> Path | None:
        if "\x00" in caminho or "\\" in caminho or ":" in caminho:
            return None
        partes = [p for p in caminho.split("/") if p]
        if any(p.startswith(".") for p in partes):
            return None                                  # .., .env, .git e afins
        alvo = (pasta_site.joinpath(*partes) if partes else pasta_site).resolve()
        if alvo != pasta_site and pasta_site not in alvo.parents:
            return None
        if alvo.is_dir():
            alvo = alvo / "index.html"
        if alvo.suffix.lower() not in TIPOS_PUBLICOS or not alvo.is_file():
            return None
        return alvo

    @app.api_route("/{caminho:path}", methods=["GET", "HEAD"], include_in_schema=False)
    def site(caminho: str, request: Request):
        alvo = resolver_publico(caminho)
        if alvo is None:
            raise NaoEncontrado()
        ua = request.headers.get("user-agent", "")
        if alvo.suffix == ".html" and estatisticas.e_visita_de_pessoa(request.method, ua, request.headers):
            try:                             # contagem anônima; nunca derruba a página
                with fabrica() as db:
                    estatisticas.registrar_visita(db, ip_cliente(request), ua)
            except Exception:
                log.warning("Falha ao contar visita.")
        # Fontes têm o nome fixo por versão: guardam por um ano. O resto (HTML, CSS, JS, imagens) o
        # navegador confere a cada visita (resposta 304 quando nada mudou). Antes, CSS e JS ficavam
        # guardados por 1 hora e uma página nova podia abrir com o estilo antigo depois de cada mudança.
        cache = "public, max-age=31536000, immutable" if alvo.suffix == ".woff2" else "no-cache"
        pedido = {t.strip().removeprefix("W/") for t in request.headers.get("if-none-match", "").split(",")}
        if alvo.suffix == ".html":
            # Página com canonical, Open Graph e dados estruturados (endereço público completo).
            corpo, etag = seo.pagina(alvo, pasta_site, base_publica())
            if etag in pedido:
                return Response(status_code=304, headers={"ETag": etag, "Cache-Control": cache})
            return Response(corpo, media_type=TIPOS_PUBLICOS[".html"], headers={"ETag": etag, "Cache-Control": cache})
        resposta = FileResponse(alvo, media_type=TIPOS_PUBLICOS[alvo.suffix.lower()], headers={"Cache-Control": cache},
                                stat_result=alvo.stat())
        etag = resposta.headers.get("etag")
        if etag and etag.removeprefix("W/") in pedido:
            return Response(status_code=304, headers={"ETag": etag, "Cache-Control": cache})
        # Na Vercel, CSS, JS, imagens e fontes ficam no cache da rede dela até o próximo deploy (cada deploy
        # tem cache próprio): o navegador continua conferindo, mas a resposta sai da borda, sem acordar o
        # servidor. As páginas HTML não entram, porque contam visitas. No site de teste (com senha) não.
        if not cfg.senha_teste:
            resposta.headers["Vercel-CDN-Cache-Control"] = "max-age=31536000"
        return resposta

    return app


def app_padrao() -> FastAPI:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    return criar_app()
