"""Criptografia de dados pessoais, senhas, 2FA (TOTP), tokens e limites de tentativa."""
from __future__ import annotations

import hashlib
import hmac
import re
import secrets
import threading
import time
from collections import defaultdict, deque
from datetime import timedelta

import pyotp
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError
from cryptography.fernet import Fernet, InvalidToken, MultiFernet


# ---------------------------------------------------------------- criptografia

class Cofre:
    """Cifra campos pessoais (Fernet: AES + HMAC) e gera índices HMAC para busca exata.

    Aceita várias chaves: a primeira cifra; as outras só decifram (rotação de chave).
    """

    def __init__(self, chaves: tuple[str, ...], chave_indice: bytes):
        try:
            self._fernet = MultiFernet([Fernet(c.encode() if isinstance(c, str) else c) for c in chaves])
        except (ValueError, TypeError) as exc:
            raise ValueError("CHAVE_DADOS inválida: gere com `py -m app.cli iniciar`.") from exc
        self._chave_indice = chave_indice

    def cifrar(self, texto: str | None) -> str | None:
        if texto is None:
            return None
        return self._fernet.encrypt(texto.encode("utf-8")).decode("ascii")

    def decifrar(self, token: str | None) -> str | None:
        if not token:
            return None
        try:
            return self._fernet.decrypt(token.encode("ascii")).decode("utf-8")
        except InvalidToken:
            return None

    def recifrar(self, token: str | None) -> str | None:
        return self._fernet.rotate(token.encode("ascii")).decode("ascii") if token else token

    def indice(self, valor: str) -> str:
        return hmac.new(self._chave_indice, valor.encode("utf-8"), hashlib.sha256).hexdigest()


def gerar_chave_dados() -> str:
    return Fernet.generate_key().decode("ascii")


def sha256(texto: str) -> str:
    return hashlib.sha256(texto.encode("utf-8")).hexdigest()


def comparar(a: str, b: str) -> bool:
    return hmac.compare_digest((a or "").encode(), (b or "").encode())


def novo_token(bytes_: int = 32) -> str:
    return secrets.token_urlsafe(bytes_)


# ---------------------------------------------------------------------- senhas

_hasher = PasswordHasher()  # Argon2id com parâmetros recomendados pela biblioteca
_HASH_FALSO = _hasher.hash(secrets.token_urlsafe(24))

SENHAS_COMUNS = {
    "123456789012", "senha1234567", "girocred1234", "administrador", "admin1234567",
    "qwertyuiop12", "password1234", "123456789abc", "senhasegura1",
}


def problemas_senha(senha: str, usuario: str) -> list[str]:
    problemas = []
    if len(senha) < 12:
        problemas.append("use pelo menos 12 caracteres")
    if len(senha) > 128:
        problemas.append("use no máximo 128 caracteres")
    if usuario and usuario.lower() in senha.lower():
        problemas.append("não use o nome de usuário na senha")
    if senha.lower() in SENHAS_COMUNS or len(set(senha)) < 6:
        problemas.append("escolha uma senha menos previsível")
    return problemas


def gerar_hash_senha(senha: str) -> str:
    return _hasher.hash(senha)


def senha_confere(hash_salvo: str | None, senha: str) -> bool:
    """Sempre roda o Argon2, mesmo sem usuário, para o tempo de resposta não revelar se ele existe."""
    try:
        ok = _hasher.verify(hash_salvo or _HASH_FALSO, senha)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False
    return ok and hash_salvo is not None


def precisa_atualizar_hash(hash_salvo: str) -> bool:
    try:
        return _hasher.check_needs_rehash(hash_salvo)
    except InvalidHashError:
        return False


# ------------------------------------------------------------------------- 2FA

def gerar_segredo_totp() -> str:
    return pyotp.random_base32()


def uri_totp(segredo: str, usuario: str) -> str:
    return pyotp.TOTP(segredo).provisioning_uri(name=usuario, issuer_name="GiroCred CRM")


def validar_totp(segredo: str | None, codigo: str, ultimo_passo: int) -> int | None:
    """Aceita o código do intervalo atual ou de um vizinho, uma vez só (sem reuso).

    Devolve o número do intervalo usado, que deve ser gravado para bloquear repetição.
    """
    if not segredo or not re.fullmatch(r"\d{6}", codigo or ""):
        return None
    totp = pyotp.TOTP(segredo)
    atual = int(time.time()) // 30
    for passo in (atual - 1, atual, atual + 1):
        if passo <= (ultimo_passo or 0):
            continue
        if comparar(totp.at(passo * 30), codigo):
            return passo
    return None


# ----------------------------------------------------------- limite de tentativas

class Limitador:
    """Janela deslizante em memória. Em mais de uma instância, troque por Redis."""

    def __init__(self) -> None:
        self._eventos: dict[str, deque] = defaultdict(deque)
        self._trava = threading.Lock()

    def permitir(self, chave: str, limite: int, janela_s: int) -> bool:
        agora = time.monotonic()
        with self._trava:
            fila = self._eventos[chave]
            while fila and agora - fila[0] > janela_s:
                fila.popleft()
            if len(fila) >= limite:
                return False
            fila.append(agora)
            if len(self._eventos) > 50_000:
                for k in [k for k, v in self._eventos.items() if not v]:
                    del self._eventos[k]
            return True

    def limpar(self) -> None:
        with self._trava:
            self._eventos.clear()


class LimitadorBanco:
    """Mesmo contrato do Limitador, com as tentativas guardadas no banco.

    Na Vercel cada pedido pode cair numa instância diferente: um limite só em memória deixaria
    o robô tentar à vontade. A chave vira HMAC antes de ser gravada (o IP não fica em claro).
    """

    def __init__(self, fabrica, cofre) -> None:
        self._fabrica = fabrica
        self._cofre = cofre

    def permitir(self, chave: str, limite: int, janela_s: int) -> bool:
        from sqlalchemy import func, select

        from .db import EventoLimite, agora
        marca = self._cofre.indice("limite:" + chave)
        momento = agora()
        with self._fabrica() as db:
            recentes = db.scalar(select(func.count(EventoLimite.id)).where(
                EventoLimite.chave == marca, EventoLimite.em > momento - timedelta(seconds=janela_s)))
            if recentes >= limite:
                return False
            db.add(EventoLimite(chave=marca, em=momento))
            db.commit()
            return True

    def limpar(self) -> None:
        from sqlalchemy import delete

        from .db import EventoLimite
        with self._fabrica() as db:
            db.execute(delete(EventoLimite))
            db.commit()
