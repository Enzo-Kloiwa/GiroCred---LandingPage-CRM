"""Trilha de auditoria com encadeamento por hash.

Cada linha guarda o hash da anterior. Se alguém apagar ou editar uma linha direto no
banco, `verificar_cadeia` aponta onde a cadeia quebrou. Atende ao inventário de acessos
do Decreto nº 8.771/2016 (art. 13, III) e à rastreabilidade da Resolução CMN nº 4.893/2021.
"""
from __future__ import annotations

import hashlib
import threading
from datetime import timezone

from sqlalchemy import select, text

from .db import Auditoria, agora

_trava = threading.Lock()
GENESE = "0" * 64


def _calcular(anterior: str, reg: Auditoria) -> str:
    em = reg.em if reg.em.tzinfo else reg.em.replace(tzinfo=timezone.utc)
    partes = [
        anterior,
        em.astimezone(timezone.utc).isoformat(timespec="microseconds"),
        str(reg.admin_id or ""),
        reg.usuario or "",
        reg.acao,
        reg.protocolo or "",
        reg.detalhe or "",
        reg.ip_enc or "",
    ]
    return hashlib.sha256("|".join(partes).encode("utf-8")).hexdigest()


def registrar(db, cofre, acao: str, *, admin=None, protocolo: str | None = None,
              detalhe: str | None = None, ip: str | None = None, usuario: str | None = None) -> None:
    """Grava uma linha de auditoria. Não guarde dados pessoais em `detalhe`."""
    with _trava:
        if db.get_bind().dialect.name == "postgresql":
            # Várias instâncias (Vercel) gravando ao mesmo tempo bifurcariam a cadeia. A trava vale
            # até o fim da transação, então uma linha sempre encadeia na anterior já gravada.
            db.execute(text("SELECT pg_advisory_xact_lock(7342002)"))
        ultimo = db.scalar(select(Auditoria).order_by(Auditoria.id.desc()).limit(1))
        anterior = ultimo.hash if ultimo else GENESE
        reg = Auditoria(
            em=agora(),
            admin_id=admin.id if admin else None,
            usuario=(admin.usuario if admin else usuario),
            acao=acao,
            protocolo=protocolo,
            detalhe=(detalhe or "")[:300] or None,
            ip_enc=cofre.cifrar(ip) if ip else None,
            hash_anterior=anterior,
            hash="",
        )
        reg.hash = _calcular(anterior, reg)
        db.add(reg)
        db.flush()


def verificar_cadeia(db) -> tuple[bool, int | None]:
    """Confere a cadeia inteira. Devolve (ok, id da primeira linha inconsistente)."""
    anterior = None
    for reg in db.scalars(select(Auditoria).order_by(Auditoria.id)):
        if anterior is not None and reg.hash_anterior != anterior:
            return False, reg.id
        esperado = _calcular(reg.hash_anterior, reg)
        if esperado != reg.hash:
            return False, reg.id
        anterior = reg.hash
    return True, None
