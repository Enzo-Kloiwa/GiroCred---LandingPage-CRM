"""Equipe do CRM: convites que expiram, redefinição de acesso e desativação.

Como funciona um convite:
 1. Um administrador escolhe o nome de usuário, o papel e a validade (24 h a 7 dias).
 2. O CRM gera um link com um segredo de 256 bits. Só o hash do segredo fica no banco; o link
    aparece uma única vez, para copiar ou mandar por e-mail/WhatsApp.
 3. A pessoa abre o link, cria a senha, lê o QR code no app autenticador e digita o código.
    A conta só nasce quando o código confere. O link morre ao ser usado, cancelado ou vencer.

O segredo vai depois do "#" no link: o navegador não manda essa parte ao servidor, então ele
não aparece em registro de acesso, histórico de proxy nem log da Vercel.
"""
from __future__ import annotations

import re
import uuid
from datetime import timedelta

from sqlalchemy import select

from . import auditoria
from .config import PAPEIS
from .db import Admin, Convite, Sessao, agora
from .seguranca import gerar_hash_senha, gerar_segredo_totp, novo_token, problemas_senha, sha256, uri_totp, validar_totp

VALIDADES_HORAS = (24, 48, 72, 168)
MAX_FALHAS_CODIGO = 10
TIPOS = {"novo": "Convite", "redefinir": "Redefinição de acesso"}


class RegraEquipe(ValueError):
    """Pedido bem formado, mas que quebra uma regra da equipe."""


def estado(convite: Convite, momento=None) -> str:
    momento = momento or agora()
    if convite.usado_em:
        return "usado"
    if convite.revogado_em:
        return "cancelado"
    if convite.expira_em <= momento:
        return "vencido"
    return "pendente"


def _usuario_valido(usuario: str) -> str:
    usuario = (usuario or "").strip().lower()
    if not re.fullmatch(r"[a-z0-9._-]{3,40}", usuario):
        raise RegraEquipe("Usuário inválido: use 3 a 40 caracteres entre a-z, 0-9, ponto, hífen ou sublinhado.")
    return usuario


def criar_convite(db, cofre, autor: Admin, *, usuario: str, papel: str, validade_horas: int,
                  email: str | None = None, alvo: Admin | None = None, ip: str | None = None):
    """Cria um convite novo (alvo=None) ou de redefinição de acesso (alvo = pessoa da equipe).

    Devolve (convite, segredo). O segredo não é guardado: quem chamou monta o link e o mostra uma vez.
    """
    if validade_horas not in VALIDADES_HORAS:
        raise RegraEquipe("Validade inválida.")
    momento = agora()
    if alvo is None:
        usuario = _usuario_valido(usuario)
        if papel not in PAPEIS:
            raise RegraEquipe("Papel inválido.")
        if db.scalar(select(Admin.id).where(Admin.usuario == usuario)):
            raise RegraEquipe("Já existe alguém com esse usuário. Escolha outro nome de usuário.")
        tipo = "novo"
    else:
        if not alvo.ativo:
            raise RegraEquipe("Reative a pessoa antes de redefinir o acesso dela.")
        usuario, papel, tipo = alvo.usuario, alvo.papel, "redefinir"

    # Um convite pendente por usuário: o anterior é cancelado.
    for antigo in db.scalars(select(Convite).where(Convite.usuario == usuario, Convite.usado_em.is_(None),
                                                   Convite.revogado_em.is_(None), Convite.expira_em > momento)):
        antigo.revogado_em = momento
        antigo.totp_pendente_enc = None

    segredo = novo_token(32)
    convite = Convite(
        id=str(uuid.uuid4()), token_hash=sha256(segredo), tipo=tipo, usuario=usuario, papel=papel,
        email_enc=cofre.cifrar(email) if email else None, admin_id=alvo.id if alvo else None,
        criado_por=autor.id, criado_em=momento, expira_em=momento + timedelta(hours=validade_horas),
    )
    db.add(convite)
    auditoria.registrar(db, cofre, "convite_criado" if tipo == "novo" else "redefinicao_criada", admin=autor,
                        detalhe=f"{usuario} ({papel}, vale {validade_horas} h)", ip=ip)
    return convite, segredo


def achar_pendente(db, segredo: str | None) -> Convite | None:
    if not segredo or len(segredo) > 100 or not re.fullmatch(r"[A-Za-z0-9_-]+", segredo):
        return None
    convite = db.scalar(select(Convite).where(Convite.token_hash == sha256(segredo)))
    if convite is None or estado(convite) != "pendente":
        return None
    if convite.tipo == "redefinir":
        alvo = db.get(Admin, convite.admin_id) if convite.admin_id else None
        if alvo is None or not alvo.ativo:
            return None
    return convite


def abrir(db, cofre, convite: Convite) -> dict:
    """Dados da tela do convite. Sorteia a chave de 2 fatores na primeira abertura."""
    if not convite.totp_pendente_enc:
        convite.totp_pendente_enc = cofre.cifrar(gerar_segredo_totp())
    segredo = cofre.decifrar(convite.totp_pendente_enc)
    uri = uri_totp(segredo, convite.usuario)
    autor = db.get(Admin, convite.criado_por) if convite.criado_por else None
    return {
        "tipo": convite.tipo,
        "usuario": convite.usuario,
        "papel": PAPEIS.get(convite.papel, convite.papel),
        "convidado_por": autor.usuario if autor else None,
        "expira_em": convite.expira_em.isoformat(),
        "chave": " ".join(segredo[i:i + 4] for i in range(0, len(segredo), 4)),
        "qr": qr_svg(uri),
    }


def qr_svg(texto: str) -> str | None:
    try:
        import segno
    except ImportError:          # sem o pacote, a tela mostra só a chave para digitar no app
        return None
    return segno.make(texto, error="m").svg_data_uri(scale=5, border=2, dark="#0F2431", light="#FFFFFF")


def aceitar(db, cofre, convite: Convite, senha: str, codigo: str, ip: str | None = None) -> Admin:
    problemas = problemas_senha(senha, convite.usuario)
    if problemas:
        raise RegraEquipe("Senha recusada: " + "; ".join(problemas) + ".")
    segredo = cofre.decifrar(convite.totp_pendente_enc)
    passo = validar_totp(segredo, codigo, 0) if segredo else None
    if passo is None:
        convite.falhas += 1
        if convite.falhas >= MAX_FALHAS_CODIGO:
            convite.revogado_em = agora()
            convite.totp_pendente_enc = None
            auditoria.registrar(db, cofre, "convite_bloqueado", usuario=convite.usuario,
                                detalhe="códigos errados demais", ip=ip)
            db.commit()
            raise RegraEquipe("Códigos errados demais. Este link foi cancelado: peça um novo.")
        db.commit()
        raise RegraEquipe("O código não confere. Confira se o relógio do celular está certo e use o código atual.")

    momento = agora()
    if convite.tipo == "novo":
        if db.scalar(select(Admin.id).where(Admin.usuario == convite.usuario)):
            raise RegraEquipe("Esse usuário já existe. Peça um novo convite ao administrador.")
        admin = Admin(usuario=convite.usuario, senha_hash=gerar_hash_senha(senha), totp_enc=cofre.cifrar(segredo),
                      papel=convite.papel, ativo=True, criado_em=momento, ultimo_totp_passo=passo)
        db.add(admin)
        db.flush()
        acao = "convite_aceito"
    else:
        admin = db.get(Admin, convite.admin_id)
        admin.senha_hash = gerar_hash_senha(senha)
        admin.totp_enc = cofre.cifrar(segredo)
        admin.ultimo_totp_passo = passo
        admin.falhas = 0
        admin.bloqueado_ate = None
        db.query(Sessao).filter(Sessao.admin_id == admin.id).delete()
        acao = "acesso_redefinido"
    convite.usado_em = momento
    convite.totp_pendente_enc = None
    convite.email_enc = None
    auditoria.registrar(db, cofre, acao, admin=admin, detalhe=f"{admin.usuario} ({admin.papel})", ip=ip)
    return admin


def listar(db, cofre, momento=None) -> dict:
    momento = momento or agora()
    admins = db.scalars(select(Admin).order_by(Admin.ativo.desc(), Admin.usuario)).all()
    nomes = {a.id: a.usuario for a in admins}
    recentes = db.scalars(select(Convite).where(Convite.criado_em > momento - timedelta(days=30))
                          .order_by(Convite.criado_em.desc()).limit(50)).all()
    return {
        "usuarios": [{
            "id": a.id, "usuario": a.usuario, "papel": a.papel, "papel_rotulo": PAPEIS.get(a.papel, a.papel),
            "ativo": a.ativo, "criado_em": a.criado_em.isoformat() if a.criado_em else None,
            "ultimo_login_em": a.ultimo_login_em.isoformat() if a.ultimo_login_em else None,
            "bloqueado": bool(a.bloqueado_ate and a.bloqueado_ate > momento),
        } for a in admins],
        "convites": [{
            "id": c.id, "tipo": c.tipo, "tipo_rotulo": TIPOS.get(c.tipo, c.tipo), "usuario": c.usuario,
            "papel_rotulo": PAPEIS.get(c.papel, c.papel), "estado": estado(c, momento),
            "criado_em": c.criado_em.isoformat(), "expira_em": c.expira_em.isoformat(),
            "criado_por": nomes.get(c.criado_por),
        } for c in recentes],
    }


def cancelar(db, cofre, autor: Admin, convite: Convite, ip: str | None = None) -> None:
    if estado(convite) != "pendente":
        raise RegraEquipe("Este convite já não está pendente.")
    convite.revogado_em = agora()
    convite.totp_pendente_enc = None
    auditoria.registrar(db, cofre, "convite_cancelado", admin=autor, detalhe=convite.usuario, ip=ip)


def _admins_ativos(db) -> int:
    return len(db.scalars(select(Admin.id).where(Admin.papel == "admin", Admin.ativo.is_(True))).all())


def desativar(db, cofre, autor: Admin, alvo: Admin, ip: str | None = None) -> None:
    if alvo.id == autor.id:
        raise RegraEquipe("Você não pode desativar a sua própria conta.")
    if not alvo.ativo:
        raise RegraEquipe("Essa pessoa já está desativada.")
    if alvo.papel == "admin" and _admins_ativos(db) <= 1:
        raise RegraEquipe("Precisa sobrar pelo menos um administrador ativo.")
    alvo.ativo = False
    db.query(Sessao).filter(Sessao.admin_id == alvo.id).delete()
    momento = agora()
    for c in db.scalars(select(Convite).where(Convite.admin_id == alvo.id, Convite.usado_em.is_(None),
                                              Convite.revogado_em.is_(None))):
        c.revogado_em = momento
        c.totp_pendente_enc = None
    auditoria.registrar(db, cofre, "admin_desativado", admin=autor, detalhe=alvo.usuario, ip=ip)


def reativar(db, cofre, autor: Admin, alvo: Admin, ip: str | None = None) -> None:
    if alvo.ativo:
        raise RegraEquipe("Essa pessoa já está ativa.")
    alvo.ativo = True
    alvo.falhas = 0
    alvo.bloqueado_ate = None
    auditoria.registrar(db, cofre, "admin_reativado", admin=autor, detalhe=alvo.usuario, ip=ip)


def limpar(db, momento=None) -> int:
    """Rotina diária: apaga a chave pendente de convites vencidos e os convites com mais de 90 dias."""
    from sqlalchemy import delete, update
    momento = momento or agora()
    db.execute(update(Convite).where(Convite.expira_em <= momento, Convite.totp_pendente_enc.is_not(None))
               .values(totp_pendente_enc=None, email_enc=None))
    return db.execute(delete(Convite).where(Convite.expira_em < momento - timedelta(days=90))).rowcount
