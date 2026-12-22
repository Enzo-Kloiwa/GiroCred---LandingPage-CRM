"""Configuração do GiroCred, lida de variáveis de ambiente (arquivo .env).

Em produção a aplicação se recusa a subir se faltar algo crítico ou se algum
valor estiver com cara de exemplo. Isso evita publicar com chave fraca.
"""
from __future__ import annotations

import ipaddress
import os
import re
from dataclasses import dataclass
from datetime import timedelta, timezone
from pathlib import Path

PASTA_BACK = Path(__file__).resolve().parent.parent          # app-back/
PASTA_ADMIN_UI = PASTA_BACK / "admin_ui"

# Horário de Brasília. O Brasil não tem horário de verão desde 2019 (Decreto nº 9.772/2019), então
# um deslocamento fixo basta e não depende do banco de fusos do servidor.
FUSO_BRASILIA = timezone(timedelta(hours=-3), "BRT")

# Rótulos únicos usados pela API, pelo CRM e pela validação. O quadro do CRM monta uma coluna
# por status, nesta ordem: o caminho do pedido e, no fim, as duas saídas sem contrato.
STATUS = {
    "esperando": "Esperando",
    "em_analise": "Em análise",
    "aprovado": "Aprovado",
    "contratado": "Contratado",
    "negado": "Negado",
    "desistiu": "Desistiu",
}
STATUS_INICIAL = "esperando"
STATUS_EM_ANDAMENTO = ("esperando", "em_analise", "aprovado")
STATUS_ENCERRADOS = ("contratado", "negado", "desistiu")

# Para onde cada etapa pode ir. Só contrata quem foi aprovado; pedido encerrado pode ser
# reaberto (cliente voltou ou pediu revisão da negativa, LGPD art. 20); "Contratado" volta para
# "Aprovado" só para corrigir engano e vai para "Desistiu" no arrependimento (CDC, art. 49).
TRANSICOES = {
    "esperando": ("em_analise", "aprovado", "negado", "desistiu"),
    "em_analise": ("esperando", "aprovado", "negado", "desistiu"),
    "aprovado": ("em_analise", "contratado", "negado", "desistiu"),
    "contratado": ("aprovado", "desistiu"),
    "negado": ("esperando", "em_analise"),
    "desistiu": ("esperando", "em_analise"),
}

MOTIVOS_NEGATIVA = {
    "capacidade_pagamento": "Parcela não cabe na renda informada",
    "historico_credito": "Histórico de crédito (birôs e SCR)",
    "dados_inconsistentes": "Dados inconsistentes ou identidade não confirmada",
    "suspeita_fraude": "Suspeita de fraude",
    "fora_politica": "Fora da política de crédito (valor, prazo ou perfil)",
    "outro": "Outro motivo (descrever na observação)",
}

MOTIVOS_DESISTENCIA = {
    "sem_resposta": "Cliente parou de responder",
    "taxa_ou_parcela": "Achou a taxa ou a parcela alta",
    "conseguiu_outro": "Conseguiu crédito em outro lugar",
    "nao_precisa": "Não precisa mais do dinheiro",
    "documentacao": "Não enviou os documentos",
    "arrependimento": "Arrependimento em até 7 dias após contratar (CDC, art. 49)",
    "outro": "Outro motivo (descrever na observação)",
}

# Status que exigem motivo, e de qual lista.
MOTIVOS_POR_STATUS = {"negado": MOTIVOS_NEGATIVA, "desistiu": MOTIVOS_DESISTENCIA}

FAIXAS_RENDA = {
    "ate-1500": "Até R$ 1.500",
    "1501-3000": "De R$ 1.501 a R$ 3.000",
    "3001-5000": "De R$ 3.001 a R$ 5.000",
    "5001-10000": "De R$ 5.001 a R$ 10.000",
    "acima-10000": "Acima de R$ 10.000",
}

OCUPACOES = {
    "clt": "Empregado com carteira assinada",
    "servidor": "Servidor público",
    "autonomo": "Autônomo ou trabalho informal",
    "empresario": "Empresário ou MEI",
    "aposentado": "Aposentado ou pensionista",
    "outra": "Outra",
}

PAPEIS = {"admin": "Administrador", "analista": "Analista"}

# Como chegou um contato cadastrado à mão pela equipe (aba Contatos). Opcional no cadastro.
ORIGENS_CONTATO = {
    "telefone": "Ligação",
    "whatsapp": "WhatsApp",
    "presencial": "Atendimento presencial",
    "email": "E-mail",
    "indicacao": "Indicação",
    "redes_sociais": "Redes sociais",
    "outro": "Outro",
}
SEM_ORIGEM = "nao_informado"

_EXEMPLOS_PROIBIDOS = ("troque", "exemplo", "changeme", "xxxx", "0000")


class ConfigInvalida(RuntimeError):
    """Configuração ausente ou insegura."""


def carregar_dotenv(caminho: Path) -> None:
    """Lê um .env simples (CHAVE=valor). Não sobrescreve variáveis já definidas."""
    if not caminho.exists():
        return
    for linha in caminho.read_text(encoding="utf-8").splitlines():
        linha = linha.strip()
        if not linha or linha.startswith("#") or "=" not in linha:
            continue
        chave, valor = linha.split("=", 1)
        os.environ.setdefault(chave.strip(), valor.strip().strip('"').strip("'"))


def _lista(nome: str, padrao: str = "") -> tuple[str, ...]:
    return tuple(p.strip() for p in os.environ.get(nome, padrao).split(",") if p.strip())


def _emails(nome: str) -> tuple[str, ...]:
    enderecos = tuple(e.lower() for e in _lista(nome))
    for e in enderecos:
        if not re.fullmatch(r"[^\s@,;<>\"]{1,64}@[^\s@,;<>\"]{1,190}\.[^\s@,;<>\"]{2,24}", e):
            raise ConfigInvalida(f"{nome} tem um e-mail inválido: {e}")
    return enderecos


def _inteiro(nome: str, padrao: int, minimo: int, maximo: int) -> int:
    bruto = os.environ.get(nome, str(padrao))
    try:
        valor = int(bruto)
    except ValueError as exc:
        raise ConfigInvalida(f"{nome} precisa ser um número inteiro.") from exc
    if not minimo <= valor <= maximo:
        raise ConfigInvalida(f"{nome} precisa estar entre {minimo} e {maximo}.")
    return valor


@dataclass(frozen=True)
class Config:
    ambiente: str
    database_url: str
    pasta_site: Path
    admin_path: str
    admin_redes: tuple
    admin_host: str | None
    hosts_permitidos: tuple[str, ...]
    origens_permitidas: tuple[str, ...]
    chaves_dados: tuple[str, ...]
    chave_indice: bytes
    retencao_leads_dias: int
    retencao_registros_dias: int
    retencao_auditoria_dias: int
    sessao_inatividade_min: int
    sessao_maxima_horas: int
    limite_cotacoes_ip_hora: int
    limite_cotacoes_cpf_dia: int
    # Teto diário só por CPF (com qualquer e-mail). Maior que o limite por CPF + e-mail.
    limite_cotacoes_cpf_teto_dia: int = 10
    # Hospedagem na Vercel: o IP do visitante vem no X-Forwarded-For (a Vercel reescreve esse
    # cabeçalho, então o visitante não consegue forjá-lo) e a rotina diária chega pelo Cron.
    na_vercel: bool = False
    cron_secret: str | None = None
    # Site de teste: com senha definida, o site inteiro pede usuário "teste" e esta senha.
    senha_teste: str | None = None
    # Pedido contratado: os dados ficam guardados por mais tempo (prova da origem do contrato).
    retencao_contratados_dias: int = 3650
    # Endereço público usado nos links dos e-mails (ex.: https://girocred.com.br).
    url_publica: str | None = None
    # E-mail. Sem SMTP_HOST: em desenvolvimento, as mensagens viram arquivos em dados/emails;
    # em produção, nada é enviado (o CRM avisa).
    smtp_host: str | None = None
    smtp_porta: int = 587
    smtp_usuario: str | None = None
    smtp_senha: str | None = None
    smtp_seguranca: str = "starttls"
    email_remetente: str | None = None
    emails_notificacao: tuple[str, ...] = ()
    emails_titulares: tuple[str, ...] = ()

    @property
    def producao(self) -> bool:
        return self.ambiente == "production"

    @property
    def nome_cookie(self) -> str:
        # O prefixo __Host- obriga o navegador a exigir HTTPS, Path=/ e nenhum Domain.
        return "__Host-gc_sessao" if self.producao else "gc_sessao_dev"


def normalizar_url_banco(url: str) -> str:
    """O Neon e a Vercel entregam postgres:// ou postgresql://; o SQLAlchemy precisa saber o driver."""
    for prefixo in ("postgres://", "postgresql://"):
        if url.startswith(prefixo):
            return "postgresql+psycopg://" + url[len(prefixo):]
    return url


def carregar_config(validar_producao: bool = True) -> Config:
    carregar_dotenv(PASTA_BACK / ".env")

    ambiente = os.environ.get("APP_ENV", "development").strip().lower()
    if ambiente not in {"development", "production", "test"}:
        raise ConfigInvalida("APP_ENV deve ser development, production ou test.")

    admin_path = os.environ.get("ADMIN_PATH", "").strip()
    if not re.fullmatch(r"/[A-Za-z0-9_-]{20,64}", admin_path or ""):
        raise ConfigInvalida(
            "ADMIN_PATH ausente ou fraco. Use um caminho aleatório com 20 a 64 caracteres "
            "(rode `py -m app.cli iniciar` para gerar)."
        )
    if admin_path.lower().strip("/") in {"admin", "administrator", "painel", "crm", "dashboard", "login"}:
        raise ConfigInvalida("ADMIN_PATH não pode ser um caminho adivinhável.")

    chaves = _lista("CHAVE_DADOS") + _lista("CHAVE_DADOS_ANTIGAS")
    if not chaves:
        raise ConfigInvalida("CHAVE_DADOS ausente (rode `py -m app.cli iniciar`).")
    chave_indice = os.environ.get("CHAVE_INDICE", "")
    if len(chave_indice) < 32:
        raise ConfigInvalida("CHAVE_INDICE ausente ou curta (mínimo 32 caracteres).")

    redes = []
    for item in _lista("ADMIN_IPS"):
        try:
            redes.append(ipaddress.ip_network(item, strict=False))
        except ValueError as exc:
            raise ConfigInvalida(f"ADMIN_IPS tem um valor inválido: {item}") from exc

    pasta_site = Path(os.environ.get("PASTA_SITE", str(PASTA_BACK.parent / "app-front" / "public")))
    if not pasta_site.is_absolute():
        pasta_site = (PASTA_BACK / pasta_site).resolve()

    hosts = _lista("HOSTS_PERMITIDOS", "127.0.0.1,localhost")
    origens = _lista("ORIGENS_PERMITIDAS", "http://127.0.0.1:8000,http://localhost:8000")

    cfg = Config(
        ambiente=ambiente,
        database_url=normalizar_url_banco(os.environ.get(
            "DATABASE_URL", f"sqlite:///{(PASTA_BACK / 'dados' / 'girocred.db').as_posix()}").strip()),
        pasta_site=pasta_site,
        admin_path=admin_path,
        admin_redes=tuple(redes),
        admin_host=(os.environ.get("ADMIN_HOST") or "").strip().lower() or None,
        hosts_permitidos=hosts,
        origens_permitidas=origens,
        chaves_dados=chaves,
        chave_indice=chave_indice.encode("utf-8"),
        retencao_leads_dias=_inteiro("RETENCAO_LEADS_DIAS", 180, 1, 3650),
        retencao_registros_dias=_inteiro("RETENCAO_REGISTROS_DIAS", 183, 183, 3650),
        retencao_auditoria_dias=_inteiro("RETENCAO_AUDITORIA_DIAS", 1825, 365, 7300),
        sessao_inatividade_min=_inteiro("SESSAO_INATIVIDADE_MIN", 20, 5, 120),
        sessao_maxima_horas=_inteiro("SESSAO_MAXIMA_HORAS", 8, 1, 24),
        limite_cotacoes_ip_hora=_inteiro("LIMITE_COTACOES_IP_HORA", 5, 1, 1000),
        limite_cotacoes_cpf_dia=_inteiro("LIMITE_COTACOES_CPF_DIA", 3, 1, 100),
        limite_cotacoes_cpf_teto_dia=_inteiro("LIMITE_COTACOES_CPF_TETO_DIA", 10, 1, 1000),
        na_vercel=os.environ.get("VERCEL") == "1",
        cron_secret=(os.environ.get("CRON_SECRET") or "").strip() or None,
        senha_teste=(os.environ.get("SENHA_TESTE") or "").strip() or None,
        retencao_contratados_dias=_inteiro("RETENCAO_CONTRATADOS_DIAS", 3650, 180, 7300),
        url_publica=(os.environ.get("URL_PUBLICA") or "").strip().rstrip("/") or None,
        smtp_host=(os.environ.get("SMTP_HOST") or "").strip() or None,
        smtp_porta=_inteiro("SMTP_PORTA", 587, 1, 65535),
        smtp_usuario=(os.environ.get("SMTP_USUARIO") or "").strip() or None,
        smtp_senha=(os.environ.get("SMTP_SENHA") or "").strip() or None,
        smtp_seguranca=(os.environ.get("SMTP_SEGURANCA") or "starttls").strip().lower(),
        email_remetente=(os.environ.get("EMAIL_REMETENTE") or "").strip() or None,
        emails_notificacao=_emails("EMAILS_NOTIFICACAO"),
        emails_titulares=_emails("EMAILS_TITULARES") or _emails("EMAILS_NOTIFICACAO"),
    )
    if cfg.senha_teste is not None and len(cfg.senha_teste) < 12:
        raise ConfigInvalida("SENHA_TESTE precisa ter pelo menos 12 caracteres (ou ser removida).")
    if cfg.limite_cotacoes_cpf_teto_dia < cfg.limite_cotacoes_cpf_dia:
        raise ConfigInvalida("LIMITE_COTACOES_CPF_TETO_DIA precisa ser maior ou igual a LIMITE_COTACOES_CPF_DIA.")
    if cfg.smtp_seguranca not in {"starttls", "ssl"}:
        raise ConfigInvalida("SMTP_SEGURANCA deve ser starttls (porta 587) ou ssl (porta 465).")
    if cfg.smtp_host and not cfg.email_remetente:
        raise ConfigInvalida("Com SMTP_HOST definido, informe também EMAIL_REMETENTE.")

    if validar_producao and cfg.producao:
        _validar_producao(cfg)
    return cfg


def _validar_producao(cfg: Config) -> None:
    problemas = []
    if any(h in {"*", "localhost", "127.0.0.1"} for h in cfg.hosts_permitidos):
        problemas.append("HOSTS_PERMITIDOS deve listar só os domínios reais.")
    if not cfg.origens_permitidas or any(not o.startswith("https://") for o in cfg.origens_permitidas):
        problemas.append("ORIGENS_PERMITIDAS deve ter só origens https://.")
    if cfg.database_url.startswith("sqlite"):
        problemas.append("Use um banco gerenciado (PostgreSQL) com criptografia e backup em produção.")
    if "preencher" in " ".join((cfg.database_url, *cfg.hosts_permitidos, *cfg.origens_permitidas,
                                cfg.url_publica or "", cfg.email_remetente or "", *cfg.emails_notificacao,
                                *cfg.emails_titulares)).lower():
        problemas.append("Preencha DATABASE_URL, HOSTS_PERMITIDOS, ORIGENS_PERMITIDAS, URL_PUBLICA e os e-mails "
                         "no .env de produção.")
    if cfg.url_publica and not cfg.url_publica.startswith("https://"):
        problemas.append("URL_PUBLICA deve começar com https://.")
    if cfg.na_vercel and len(cfg.cron_secret or "") < 32:
        problemas.append("CRON_SECRET ausente ou curto (mínimo 32 caracteres): sem ele a limpeza diária não roda.")
    texto = " ".join(cfg.chaves_dados) + cfg.chave_indice.decode() + cfg.admin_path + (cfg.cron_secret or "")
    if any(p in texto.lower() for p in _EXEMPLOS_PROIBIDOS):
        problemas.append("Há chave ou caminho com valor de exemplo.")
    if problemas:
        raise ConfigInvalida("Configuração de produção insegura: " + " ".join(problemas))
