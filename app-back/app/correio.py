"""Envio de e-mail do GiroCred (SMTP).

Três modos, escolhidos pela configuração:
  - smtp:     SMTP_HOST definido. Envia de verdade (STARTTLS na 587 ou SSL na 465).
  - arquivo:  sem SMTP em desenvolvimento. Cada mensagem vira um .eml em dados/emails,
              para conferir o texto sem mandar nada.
  - memoria:  nos testes automáticos. As mensagens ficam numa lista.
  - desligado: sem SMTP em produção. Nada sai; o CRM mostra o aviso.

Regra de conteúdo: e-mail não é canal seguro. Avisos internos não levam nome, CPF, celular nem
o endereço secreto do CRM. Só o titular recebe dados dele, e por link que expira.
"""
from __future__ import annotations

import logging
import smtplib
import ssl
from datetime import datetime, timezone
from email.message import EmailMessage
from email.utils import format_datetime, make_msgid
from pathlib import Path

from .config import PASTA_BACK, Config

log = logging.getLogger("girocred.correio")

PASTA_EMAILS = PASTA_BACK / "dados" / "emails"


class Correio:
    def __init__(self, cfg: Config, pasta: Path | None = None):
        self.cfg = cfg
        self.pasta = pasta or PASTA_EMAILS
        self.caixa: list[EmailMessage] = []   # modo memória (testes)
        if cfg.smtp_host:
            self.modo = "smtp"
        elif cfg.ambiente == "test":
            self.modo = "memoria"
        elif cfg.producao:
            self.modo = "desligado"
        else:
            self.modo = "arquivo"

    @property
    def ativo(self) -> bool:
        return self.modo != "desligado"

    @property
    def remetente(self) -> str:
        return self.cfg.email_remetente or "GiroCred <nao-responda@girocred.invalid>"

    def montar(self, para: list[str] | tuple[str, ...], assunto: str, texto: str) -> EmailMessage:
        msg = EmailMessage()
        msg["From"] = self.remetente
        msg["To"] = ", ".join(para)
        msg["Subject"] = assunto
        msg["Date"] = format_datetime(datetime.now(timezone.utc))
        dominio = self.remetente.rsplit("@", 1)[-1].strip(">").strip() or "girocred.invalid"
        msg["Message-ID"] = make_msgid(domain=dominio)
        msg["Auto-Submitted"] = "auto-generated"
        msg.set_content(texto, charset="utf-8")
        return msg

    def enviar(self, para, assunto: str, texto: str) -> bool:
        """Devolve True se a mensagem saiu (ou foi guardada no modo de teste). Nunca levanta erro."""
        para = [p for p in (para or ()) if p]
        if not para or not self.ativo:
            return False
        try:
            msg = self.montar(para, assunto, texto)
        except (ValueError, TypeError):
            log.warning("E-mail recusado na montagem (endereço ou assunto inválido).")
            return False
        try:
            if self.modo == "memoria":
                self.caixa.append(msg)
            elif self.modo == "arquivo":
                self.pasta.mkdir(parents=True, exist_ok=True)
                nome = datetime.now().strftime("%Y%m%d-%H%M%S-%f") + ".eml"
                (self.pasta / nome).write_bytes(bytes(msg))
            else:
                self._smtp(msg)
            return True
        except (OSError, smtplib.SMTPException) as exc:
            log.warning("Falha ao enviar e-mail (%s).", type(exc).__name__)
            return False

    def _smtp(self, msg: EmailMessage) -> None:
        contexto = ssl.create_default_context()
        if self.cfg.smtp_seguranca == "ssl":
            servidor = smtplib.SMTP_SSL(self.cfg.smtp_host, self.cfg.smtp_porta, timeout=10, context=contexto)
        else:
            servidor = smtplib.SMTP(self.cfg.smtp_host, self.cfg.smtp_porta, timeout=10)
        with servidor:
            if self.cfg.smtp_seguranca != "ssl":
                servidor.starttls(context=contexto)
            if self.cfg.smtp_usuario:
                servidor.login(self.cfg.smtp_usuario, self.cfg.smtp_senha or "")
            servidor.send_message(msg)


def mascarar_email(email: str) -> str:
    """ana.souza@empresa.com.br -> a***@empresa.com.br (para mostrar no CRM sem expor o endereço)."""
    if "@" not in email:
        return "***"
    nome, dominio = email.split("@", 1)
    return (nome[:1] or "*") + "***@" + dominio
