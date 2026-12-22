"""Comandos de administração. Contas do CRM só nascem aqui, nunca pela web.

Uso (na pasta app-back, com a venv ativa):
  py -m app.cli iniciar                       cria o .env com chaves e caminho secreto
  py -m app.cli criar-admin --usuario seu.usuario --papel admin
  py -m app.cli desativar-admin --usuario seu.usuario
  py -m app.cli redefinir-2fa --usuario seu.usuario
  py -m app.cli encerrar-sessoes
  py -m app.cli expurgar                      rotina diária de retenção (agende no sistema)
  py -m app.cli verificar-auditoria
  py -m app.cli rotacionar-chave              recifra os dados com a chave nova
  py -m app.cli semear-demo --quantidade 15   pedidos fictícios (só fora de produção)
  py -m app.cli preparar-publicacao           monta ../publicacao para subir na Vercel
"""
from __future__ import annotations

import argparse
import getpass
import random
import re
import secrets
import shutil
import sys
import uuid
from datetime import date, timedelta
from pathlib import Path

from .config import MOTIVOS_DESISTENCIA, PAPEIS, PASTA_BACK, carregar_config
from .db import (Admin, AutorizacaoSCR, Auditoria, ContatoManual, Convite, HistoricoStatus, Lead, Nota,
                 RegistroAcesso, Sessao, SolicitacaoTitular, VisitaDia, agora, criar_engine,
                 criar_fabrica_sessoes, criar_tabelas)
from .seguranca import (Cofre, gerar_chave_dados, gerar_hash_senha, gerar_segredo_totp,
                        problemas_senha, uri_totp)
from . import auditoria, servicos

MODELO_ENV = """# GiroCred — configuração. NUNCA versione este arquivo (já está no .gitignore).
APP_ENV=development

# Caminho secreto do CRM. Não divulgue. /admin e similares sempre dão 404.
ADMIN_PATH={admin_path}

# Chaves de criptografia dos dados pessoais. Perdeu a chave = perdeu os dados.
# Guarde uma cópia num cofre de senhas, fora do servidor.
CHAVE_DADOS={chave_dados}
CHAVE_DADOS_ANTIGAS=
CHAVE_INDICE={chave_indice}

# Banco: SQLite só para desenvolvimento. Em produção, PostgreSQL gerenciado.
# DATABASE_URL=postgresql+psycopg://usuario:senha@host:5432/girocred

# Domínios e origens aceitos (em produção, só https://seu-dominio).
HOSTS_PERMITIDOS=127.0.0.1,localhost
ORIGENS_PERMITIDAS=http://127.0.0.1:8000,http://localhost:8000

# Restrições extras do CRM (opcionais, recomendadas em produção):
# ADMIN_IPS=200.100.50.0/24,177.10.20.30/32
# ADMIN_HOST=painel.girocred.com.br

# Pasta do site público (landing). Padrão: ../app-front/public
# PASTA_SITE=../app-front/public

# Prazos (dias). Definir com o jurídico; constam no Aviso de Privacidade.
RETENCAO_LEADS_DIAS=180
RETENCAO_REGISTROS_DIAS=183
RETENCAO_AUDITORIA_DIAS=1825

# Pedido que virou contrato: os dados da cotação ficam guardados mais tempo (dias).
RETENCAO_CONTRATADOS_DIAS=3650

# ---------------------------------------------------------------- e-mail
# Endereço público do site, usado nos links dos e-mails (em produção, https://).
# URL_PUBLICA=https://girocred.com.br
# Servidor de envio (Resend, Brevo, Amazon SES, Google Workspace...). Sem SMTP_HOST,
# em desenvolvimento os e-mails viram arquivos em dados/emails (nada é enviado).
# SMTP_HOST=smtp.seuprovedor.com
# SMTP_PORTA=587
# SMTP_SEGURANCA=starttls
# SMTP_USUARIO=
# SMTP_SENHA=
# EMAIL_REMETENTE=GiroCred <nao-responda@seudominio.com.br>
# Quem recebe o aviso de pedido novo (separe por vírgula):
# EMAILS_NOTIFICACAO=comercial@seudominio.com.br
# Quem recebe os pedidos de titulares (padrão: os mesmos de cima):
# EMAILS_TITULARES=encarregado@seudominio.com.br

SESSAO_INATIVIDADE_MIN=20
SESSAO_MAXIMA_HORAS=8
LIMITE_COTACOES_IP_HORA=5
LIMITE_COTACOES_CPF_DIA=3
LIMITE_COTACOES_CPF_TETO_DIA=10
"""

NOMES_DEMO = ["Ana", "Bruno", "Carla", "Diego", "Elisa", "Fábio", "Gabriela", "Heitor", "Isabela",
              "João", "Karina", "Lucas", "Marina", "Nicolas", "Olívia", "Paulo", "Renata", "Samuel"]
SOBRENOMES_DEMO = ["Almeida", "Barbosa", "Cardoso", "Dias", "Esteves", "Ferraz", "Gomes", "Lima",
                   "Moraes", "Nogueira", "Prado", "Queiroz", "Ribeiro", "Souza", "Teixeira"]


def _contexto():
    cfg = carregar_config()
    engine = criar_engine(cfg.database_url)
    if cfg.database_url.startswith("sqlite:///"):
        from pathlib import Path
        Path(cfg.database_url.removeprefix("sqlite:///")).parent.mkdir(parents=True, exist_ok=True)
    criar_tabelas(engine)
    return cfg, criar_fabrica_sessoes(engine), Cofre(cfg.chaves_dados, cfg.chave_indice)


def iniciar(_args) -> int:
    destino = PASTA_BACK / ".env"
    if destino.exists():
        print("O arquivo .env já existe. Nada foi alterado.")
        return 1
    conteudo = MODELO_ENV.format(
        admin_path="/" + secrets.token_urlsafe(24),
        chave_dados=gerar_chave_dados(),
        chave_indice=secrets.token_urlsafe(48),
    )
    destino.write_text(conteudo, encoding="utf-8")
    try:
        destino.chmod(0o600)
    except OSError:
        pass
    caminho = re.search(r"^ADMIN_PATH=(.+)$", conteudo, re.M).group(1)
    print(".env criado com chaves novas.")
    print(f"Endereço do CRM (guarde em local seguro): http://127.0.0.1:8000{caminho}/")
    print("Próximo passo: py -m app.cli criar-admin --usuario seu.nome --papel admin")
    return 0


def _ler_senha(usuario: str) -> str:
    while True:
        senha = getpass.getpass("Senha (mínimo 12 caracteres): ")
        problemas = problemas_senha(senha, usuario)
        if problemas:
            print("Senha recusada: " + "; ".join(problemas) + ".")
            continue
        if getpass.getpass("Repita a senha: ") != senha:
            print("As senhas não conferem.")
            continue
        return senha


def _mostrar_totp(segredo: str, usuario: str) -> None:
    uri = uri_totp(segredo, usuario)
    print("\nConfigure o código de 2 fatores num app autenticador (Google Authenticator, Microsoft")
    print("Authenticator, 1Password etc.) usando a chave abaixo. Ela aparece só agora.\n")
    print(f"  Chave: {segredo}")
    print(f"  Link:  {uri}\n")
    try:
        import qrcode  # opcional: pip install qrcode
        qr = qrcode.QRCode(border=1)
        qr.add_data(uri)
        qr.print_ascii(invert=True)
    except ImportError:
        print("(Para ver um QR code aqui, instale o pacote opcional: pip install qrcode)")


def criar_admin(args) -> int:
    usuario = args.usuario.strip().lower()
    if not re.fullmatch(r"[a-z0-9._-]{3,40}", usuario):
        print("Usuário inválido: use 3 a 40 caracteres entre a-z, 0-9, ponto, hífen ou sublinhado.")
        return 1
    if args.papel not in PAPEIS:
        print("Papel inválido: use admin ou analista.")
        return 1
    cfg, fabrica, cofre = _contexto()
    with fabrica() as db:
        if db.query(Admin).filter(Admin.usuario == usuario).first():
            print("Esse usuário já existe.")
            return 1
        senha = _ler_senha(usuario)
        segredo = gerar_segredo_totp()
        admin = Admin(usuario=usuario, senha_hash=gerar_hash_senha(senha), totp_enc=cofre.cifrar(segredo),
                      papel=args.papel, ativo=True)
        db.add(admin)
        db.flush()
        auditoria.registrar(db, cofre, "admin_criado", usuario="(cli)", detalhe=f"{usuario} ({args.papel})")
        db.commit()
    print(f"Usuário {usuario} criado como {PAPEIS[args.papel]}.")
    _mostrar_totp(segredo, usuario)
    return 0


def desativar_admin(args) -> int:
    _cfg, fabrica, cofre = _contexto()
    with fabrica() as db:
        admin = db.query(Admin).filter(Admin.usuario == args.usuario.lower()).first()
        if not admin:
            print("Usuário não encontrado.")
            return 1
        admin.ativo = False
        db.query(Sessao).filter(Sessao.admin_id == admin.id).delete()
        auditoria.registrar(db, cofre, "admin_desativado", usuario="(cli)", detalhe=admin.usuario)
        db.commit()
    print("Usuário desativado e sessões encerradas.")
    return 0


def redefinir_2fa(args) -> int:
    _cfg, fabrica, cofre = _contexto()
    with fabrica() as db:
        admin = db.query(Admin).filter(Admin.usuario == args.usuario.lower()).first()
        if not admin:
            print("Usuário não encontrado.")
            return 1
        segredo = gerar_segredo_totp()
        admin.totp_enc = cofre.cifrar(segredo)
        admin.ultimo_totp_passo = 0
        db.query(Sessao).filter(Sessao.admin_id == admin.id).delete()
        auditoria.registrar(db, cofre, "2fa_redefinido", usuario="(cli)", detalhe=admin.usuario)
        db.commit()
    _mostrar_totp(segredo, admin.usuario)
    return 0


def encerrar_sessoes(_args) -> int:
    _cfg, fabrica, cofre = _contexto()
    with fabrica() as db:
        total = db.query(Sessao).delete()
        auditoria.registrar(db, cofre, "sessoes_encerradas", usuario="(cli)", detalhe=str(total))
        db.commit()
    print(f"{total} sessão(ões) encerrada(s).")
    return 0


def expurgar(_args) -> int:
    cfg, fabrica, cofre = _contexto()
    with fabrica() as db:
        resultado = servicos.expurgar(db, cofre, cfg)
        db.commit()
    print("Expurgo concluído:", resultado)
    return 0


def verificar(_args) -> int:
    _cfg, fabrica, _cofre = _contexto()
    with fabrica() as db:
        ok, quebra = auditoria.verificar_cadeia(db)
    print("Trilha de auditoria íntegra." if ok else f"ATENÇÃO: trilha alterada a partir do registro {quebra}.")
    return 0 if ok else 2


# Colunas cifradas que a troca de chave recifra. Tabela nova com coluna *_enc entra aqui (um teste
# confere). A auditoria fica de fora: o hash da trilha cobre o IP cifrado e recifrar quebraria a corrente.
CAMPOS_CIFRADOS = {
    Lead: ["nome_enc", "cpf_enc", "nascimento_enc", "celular_enc", "email_enc", "origem_ip_enc", "origem_ua_enc"],
    Nota: ["texto_enc"], Admin: ["totp_enc"], Sessao: ["ip_enc"], Auditoria: [],
    AutorizacaoSCR: ["nome_enc", "cpf_enc", "ip_enc"], RegistroAcesso: ["ip_enc"],
    Convite: ["email_enc", "totp_pendente_enc"],
    SolicitacaoTitular: ["email_enc", "detalhe_enc", "resposta_enc"],
    ContatoManual: ["nome_enc", "cpf_enc", "celular_enc", "email_enc"],
}


def rotacionar(_args) -> int:
    """Depois de pôr a chave nova em CHAVE_DADOS e a antiga em CHAVE_DADOS_ANTIGAS."""
    _cfg, fabrica, cofre = _contexto()
    with fabrica() as db:
        total = 0
        for modelo, nomes in CAMPOS_CIFRADOS.items():
            for obj in db.query(modelo).all():
                for nome in nomes:
                    setattr(obj, nome, cofre.recifrar(getattr(obj, nome)))
                    total += 1
        auditoria.registrar(db, cofre, "chave_rotacionada", usuario="(cli)", detalhe=f"{total} campos")
        db.commit()
    print(f"{total} campos recifrados. Agora pode remover a chave antiga de CHAVE_DADOS_ANTIGAS.")
    return 0


def _cpf_ficticio() -> str:
    base = [random.randint(0, 9) for _ in range(9)]
    for tamanho in (9, 10):
        soma = sum(base[i] * (tamanho + 1 - i) for i in range(tamanho))
        base.append((soma * 10) % 11 % 10)
    return "".join(map(str, base))


DDDS_DEMO = (11, 21, 31, 41, 51, 61, 71, 81, 83, 85, 91, 92)


# Caminhos que um pedido fictício percorre até a etapa final (com o motivo, quando há).
CAMINHOS_DEMO = [
    (["esperando"], 5),
    (["esperando", "em_analise"], 4),
    (["esperando", "em_analise", "aprovado"], 3),
    (["esperando", "em_analise", "aprovado", "contratado"], 3),
    (["esperando", "em_analise", "negado"], 3),
    (["esperando", "desistiu"], 1),
    (["esperando", "em_analise", "aprovado", "desistiu"], 1),
]
MOTIVOS_NEGATIVA_DEMO = ["capacidade_pagamento", "historico_credito", "fora_politica", "dados_inconsistentes"]


def semear_demo(args) -> int:
    cfg, fabrica, cofre = _contexto()
    if cfg.producao:
        print("Recusado: não se cria dado fictício em produção.")
        return 1
    from .validacao import Cotacao
    momento = agora()
    with fabrica() as db:
        for i in range(args.quantidade):
            nome = f"{random.choice(NOMES_DEMO)} {random.choice(SOBRENOMES_DEMO)} {random.choice(SOBRENOMES_DEMO)}"
            nascimento = date.today() - timedelta(days=random.randint(19 * 365, 70 * 365))
            dados = Cotacao(
                valor=random.choice([1500, 2500, 3000, 5000, 8000, 12000]),
                parcelas=random.choice([6, 10, 12, 18, 24]),
                nome=nome, cpf=_cpf_ficticio(), data_nascimento=nascimento,
                celular=f"{random.choice(DDDS_DEMO)}9{random.randint(10000000, 99999999)}",
                email=f"demo{i}.{uuid.uuid4().hex[:6]}@exemplo.com.br",
                faixa_renda=random.choice(["ate-1500", "1501-3000", "3001-5000", "5001-10000"]),
                ocupacao=random.choice(["clt", "autonomo", "servidor", "aposentado", "empresario"]),
                autorizacao_scr=True, declaracao_titular=True, marketing_optin=random.random() < 0.3,
                versao_textos="cotacao-v1-2026-12",
            )
            protocolo = servicos.criar_lead(db, cofre, cfg, dados, "127.0.0.1", "semear-demo")
            lead = db.query(Lead).filter(Lead.protocolo == protocolo).one()
            atraso = timedelta(days=random.randint(0, 29), hours=random.randint(0, 20))
            lead.criado_em -= atraso
            lead.autorizacao_scr_em = lead.declaracao_titular_em = lead.criado_em
            lead.retencao_ate = lead.criado_em + timedelta(days=cfg.retencao_leads_dias)
            lead.status_desde = lead.criado_em
            lead.historico[0].em = lead.criado_em
            caminho = random.choices([c for c, _ in CAMINHOS_DEMO], weights=[p for _, p in CAMINHOS_DEMO])[0]
            quando = lead.criado_em
            for de, para in zip(caminho, caminho[1:]):
                quando = min(quando + timedelta(hours=random.randint(2, 30)), momento - timedelta(minutes=5))
                motivo = None
                if para == "negado":
                    motivo = random.choice(MOTIVOS_NEGATIVA_DEMO)
                elif para == "desistiu":
                    motivo = random.choice([m for m in MOTIVOS_DESISTENCIA if m not in ("outro", "arrependimento")])
                lead.historico.append(HistoricoStatus(de=de, para=para, motivo=motivo, em=quando))
                lead.status, lead.status_desde, lead.motivo_negativa = para, quando, motivo
            db.commit()
        # Visitas fictícias dos últimos 45 dias, para os gráficos terem o que mostrar.
        hoje = momento.date()
        for d in range(45):
            dia = hoje - timedelta(days=d)
            if db.get(VisitaDia, dia) is None:
                visitantes = random.randint(25, 140)
                db.add(VisitaDia(dia=dia, visitantes=visitantes, visualizacoes=visitantes + random.randint(5, 90)))
        db.commit()
    print(f"{args.quantidade} pedidos fictícios criados (e visitas fictícias dos últimos 45 dias).")
    return 0



# ------------------------------------------------------------------ publicação (Vercel + Neon)

MARCA_PUBLICACAO = ".girocred-publicacao"

ENV_PRODUCAO = """# GiroCred — PRODUÇÃO. Este arquivo NÃO sobe para a Vercel (está no .vercelignore).
# 1) Copie estas variáveis para a Vercel: projeto → Settings → Environment Variables,
#    marcando SÓ "Production". (DATABASE_URL a integração do Neon já cria lá sozinha.)
# 2) Guarde uma cópia num cofre de senhas. Perdeu CHAVE_DADOS = perdeu os dados.
# 3) Use este arquivo para rodar, desta pasta, os comandos de administração em produção.
APP_ENV=production

# Endereço do CRM: https://SEU-DOMINIO{admin_path}/  (não divulgue)
ADMIN_PATH={admin_path}

CHAVE_DADOS={chave_dados}
CHAVE_DADOS_ANTIGAS=
CHAVE_INDICE={chave_indice}

# A Vercel manda este segredo ao chamar a limpeza diária (Cron). Mínimo 32 caracteres.
CRON_SECRET={cron_secret}

# Banco Neon em São Paulo: na Vercel, aba Storage → seu banco → DATABASE_URL (a com -pooler).
DATABASE_URL=PREENCHER

# Seu domínio e o endereço de produção da Vercel (ex.: girocred.vercel.app), separados por vírgula.
HOSTS_PERMITIDOS=PREENCHER.com.br,www.PREENCHER.com.br,PREENCHER.vercel.app
ORIGENS_PERMITIDAS=https://PREENCHER.com.br,https://www.PREENCHER.com.br

# Site de teste: enquanto esta linha existir, o site inteiro pede o usuário "teste" e esta senha,
# e o Google não indexa. Apague esta linha (aqui e na Vercel) quando o site for ao ar de verdade.
SENHA_TESTE={senha_teste}

# Opcional: só deixar o CRM abrir a partir da internet do escritório (IPs fixos).
# ADMIN_IPS=200.100.50.10/32

PASTA_SITE=site
RETENCAO_LEADS_DIAS=180
RETENCAO_REGISTROS_DIAS=183
RETENCAO_AUDITORIA_DIAS=1825
RETENCAO_CONTRATADOS_DIAS=3650

# E-mail (avisos de pedido novo, convites da equipe e página "Seus dados").
# Sem SMTP_HOST nada é enviado: os convites saem só por link e o titular não recebe o link.
URL_PUBLICA=https://PREENCHER.com.br
# SMTP_HOST=smtp.seuprovedor.com
# SMTP_PORTA=587
# SMTP_SEGURANCA=starttls
# SMTP_USUARIO=
# SMTP_SENHA=
# EMAIL_REMETENTE=GiroCred <nao-responda@PREENCHER.com.br>
# EMAILS_NOTIFICACAO=comercial@PREENCHER.com.br
# EMAILS_TITULARES=encarregado@PREENCHER.com.br

SESSAO_INATIVIDADE_MIN=20
SESSAO_MAXIMA_HORAS=8
LIMITE_COTACOES_IP_HORA=5
LIMITE_COTACOES_CPF_DIA=3
LIMITE_COTACOES_CPF_TETO_DIA=10
"""

INDEX_VERCEL = (
    '"""Ponto de entrada na Vercel: expõe o app FastAPI do GiroCred (site + API + CRM)."""\n'
    "import os\n\n"
    'os.environ.setdefault("PASTA_SITE", "site")\n\n'
    "from app.main import app_padrao  # noqa: E402\n\n"
    "app = app_padrao()\n"
)

VERCEL_JSON = """{
  "$schema": "https://openapi.vercel.sh/vercel.json",
  "regions": ["gru1"],
  "functions": {
    "index.py": { "maxDuration": 30, "includeFiles": "{site,admin_ui}/**" }
  },
  "crons": [
    { "path": "/api/tarefas/expurgo", "schedule": "0 6 * * *" }
  ]
}
"""

VERCELIGNORE = """# Nunca sobe para a Vercel
.env
.env.*
__pycache__/
*.pyc
.venv/
venv/
dados/
*.db
*.sqlite
*.sqlite3
tests/
"""


def _requisitos() -> list[str]:
    linhas = []
    for linha in (PASTA_BACK / "requirements.txt").read_text(encoding="utf-8").splitlines():
        linha = linha.split("#", 1)[0].strip()
        if linha:
            linhas.append(linha)
    return linhas


def preparar_publicacao(args) -> int:
    destino = Path(args.destino).resolve() if args.destino else (PASTA_BACK.parent / "publicacao").resolve()
    site = Path(args.site).resolve() if args.site else (PASTA_BACK.parent / "app-front" / "public").resolve()
    if not (site / "index.html").is_file():
        print(f"Não achei o site em {site} (falta index.html). Use --site para indicar a pasta.")
        return 1
    # Trava de segurança: esta rotina apaga e recria pastas dentro do destino. Só aceita uma pasta
    # vazia ou criada por ela (com a marca), nunca o projeto ou uma pasta que o contenha.
    if (destino in {PASTA_BACK, site, *PASTA_BACK.parents, *site.parents}
            or PASTA_BACK in destino.parents or site in destino.parents or (destino / ".git").exists()):
        print(f"Destino recusado: {destino}. Escolha uma pasta nova, fora de app-back e do site.")
        return 1
    if destino.exists() and any(destino.iterdir()) and not (destino / MARCA_PUBLICACAO).exists():
        print(f"{destino} já existe e não foi criada por este comando. Escolha outra pasta.")
        return 1
    destino.mkdir(parents=True, exist_ok=True)
    (destino / MARCA_PUBLICACAO).write_text("Pasta gerada por: py -m app.cli preparar-publicacao\n",
                                            encoding="utf-8")

    ignorar = shutil.ignore_patterns("__pycache__", "*.pyc")
    for origem, nome in ((PASTA_BACK / "app", "app"), (PASTA_BACK / "admin_ui", "admin_ui"), (site, "site")):
        alvo = destino / nome
        if alvo.exists():
            shutil.rmtree(alvo)
        shutil.copytree(origem, alvo, ignore=ignorar)

    requisitos = _requisitos()
    if not any(r.lower().startswith("psycopg") for r in requisitos):
        requisitos.append("psycopg[binary]>=3.2,<4")
    (destino / "requirements.txt").write_text("\n".join(requisitos) + "\n", encoding="utf-8")
    dependencias = ",\n".join(f'    "{r}"' for r in requisitos)
    (destino / "pyproject.toml").write_text(
        '[project]\nname = "girocred"\nversion = "1.0.0"\nrequires-python = ">=3.12"\n'
        f"dependencies = [\n{dependencias},\n]\n\n[tool.vercel]\nentrypoint = \"index:app\"\n",
        encoding="utf-8")
    (destino / "index.py").write_text(INDEX_VERCEL, encoding="utf-8")
    (destino / "vercel.json").write_text(VERCEL_JSON, encoding="utf-8")
    (destino / ".vercelignore").write_text(VERCELIGNORE, encoding="utf-8")
    (destino / ".python-version").write_text("3.13\n", encoding="utf-8")

    env = destino / ".env"
    criado = not env.exists()
    if criado:   # segredos de produção: gerados uma única vez, nunca sobrescritos
        env.write_text(ENV_PRODUCAO.format(
            admin_path="/" + secrets.token_urlsafe(24),
            chave_dados=gerar_chave_dados(),
            chave_indice=secrets.token_urlsafe(48),
            cron_secret=secrets.token_urlsafe(48),
            senha_teste=secrets.token_urlsafe(12),
        ), encoding="utf-8")
        try:
            env.chmod(0o600)
        except OSError:
            pass

    print(f"Pasta de publicação pronta: {destino}")
    if criado:
        print("Segredos de produção criados em .env (só nesta pasta; não sobem para a Vercel).")
    else:
        print("O .env de produção já existia e foi mantido.")
    print("Próximos passos: docs/PUBLICAR.md")
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="py -m app.cli", description="Administração do GiroCred")
    sub = parser.add_subparsers(dest="comando", required=True)
    sub.add_parser("iniciar").set_defaults(func=iniciar)
    p = sub.add_parser("criar-admin")
    p.add_argument("--usuario", required=True)
    p.add_argument("--papel", default="analista", choices=list(PAPEIS))
    p.set_defaults(func=criar_admin)
    p = sub.add_parser("desativar-admin")
    p.add_argument("--usuario", required=True)
    p.set_defaults(func=desativar_admin)
    p = sub.add_parser("redefinir-2fa")
    p.add_argument("--usuario", required=True)
    p.set_defaults(func=redefinir_2fa)
    sub.add_parser("encerrar-sessoes").set_defaults(func=encerrar_sessoes)
    sub.add_parser("expurgar").set_defaults(func=expurgar)
    sub.add_parser("verificar-auditoria").set_defaults(func=verificar)
    sub.add_parser("rotacionar-chave").set_defaults(func=rotacionar)
    p = sub.add_parser("preparar-publicacao")
    p.add_argument("--destino", help="pasta de saída (padrão: ../publicacao)")
    p.add_argument("--site", help="pasta do site (padrão: ../app-front/public)")
    p.set_defaults(func=preparar_publicacao)
    p = sub.add_parser("semear-demo")
    p.add_argument("--quantidade", type=int, default=15)
    p.set_defaults(func=semear_demo)
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
