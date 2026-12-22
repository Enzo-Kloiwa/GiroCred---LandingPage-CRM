"""Contatos cadastrados à mão pela equipe (aba Contatos do CRM).

Para quem falou com a GiroCred por telefone, WhatsApp, e-mail ou pessoalmente e pediu retorno.
Não é pedido de crédito: não tem valor, parcelas nem a autorização de consulta ao SCR, que só a
própria pessoa dá no formulário do site. Por isso o próximo passo é mandar o link do formulário.

Quando a pessoa manda o formulário (mesmo CPF), o cadastro manual é apagado, o pedido passa a valer
e a ficha ganha uma nota automática contando que o contato começou pela equipe. O cadastro também
some no prazo de retenção da cotação não contratada (RETENCAO_LEADS_DIAS) ou se o titular pedir.

Dados pessoais ficam cifrados (como nos pedidos); o CPF tem índice HMAC para achar repetidos.
"""
from __future__ import annotations

import uuid
from datetime import timedelta

from sqlalchemy import delete, select

from . import auditoria
from .config import FUSO_BRASILIA, ORIGENS_CONTATO, SEM_ORIGEM
from .db import Admin, ContatoManual, Lead, Nota, agora

ROTULO_SEM_ORIGEM = "Não informado"


class CpfComPedido(Exception):
    """Já existe pedido ativo com esse CPF: o certo é abrir a ficha dele."""

    def __init__(self, lead: Lead):
        super().__init__(lead.protocolo)
        self.lead = lead


class CpfJaCadastrado(Exception):
    """Esse CPF já está nos contatos cadastrados à mão."""

    def __init__(self, contato: ContatoManual):
        super().__init__(contato.id)
        self.contato = contato


def rotulo_origem(codigo: str | None) -> str:
    return ORIGENS_CONTATO.get(codigo or SEM_ORIGEM, ROTULO_SEM_ORIGEM)


def _ref(contato: ContatoManual) -> str:
    """Referência curta para a auditoria (nunca nome, CPF ou contato)."""
    return "contato " + contato.id[:8]


def _quando(dt) -> str:
    return dt.astimezone(FUSO_BRASILIA).strftime("%d/%m/%Y às %H:%M")


def criar(db, cofre, cfg, admin: Admin, dados, ip: str | None) -> ContatoManual:
    indice = cofre.indice(dados.cpf)
    pedido = db.scalars(select(Lead).where(Lead.cpf_indice == indice, Lead.anonimizado_em.is_(None))
                        .order_by(Lead.criado_em.desc())).first()
    if pedido is not None:
        raise CpfComPedido(pedido)
    existente = db.scalars(select(ContatoManual).where(ContatoManual.cpf_indice == indice)).first()
    if existente is not None:
        raise CpfJaCadastrado(existente)
    momento = agora()
    contato = ContatoManual(
        id=str(uuid.uuid4()),
        criado_em=momento,
        criado_por=admin.id,
        origem=dados.origem,
        nome_enc=cofre.cifrar(dados.nome),
        cpf_enc=cofre.cifrar(dados.cpf),
        cpf_indice=indice,
        celular_enc=cofre.cifrar(dados.celular),
        email_enc=cofre.cifrar(dados.email),
        pedido_de_contato_em=momento,
        retencao_ate=momento + timedelta(days=cfg.retencao_leads_dias),
    )
    db.add(contato)
    db.flush()
    auditoria.registrar(db, cofre, "contato_manual_criado", admin=admin, ip=ip,
                        detalhe=f"{_ref(contato)}; origem: {rotulo_origem(dados.origem)}; "
                                "quem cadastrou confirmou que a pessoa pediu ou aceitou o contato")
    return contato


def obter(db, contato_id: str) -> ContatoManual | None:
    if not contato_id or len(contato_id) > 36:
        return None
    return db.get(ContatoManual, contato_id)


def marcar_contatado(db, cofre, admin: Admin, contato: ContatoManual, contatado: bool, ip: str | None) -> None:
    contato.contatado_em = agora() if contatado else None
    contato.contatado_por = admin.id if contatado else None
    auditoria.registrar(db, cofre, "contato_manual_contatado" if contatado else "contato_manual_reaberto",
                        admin=admin, ip=ip, detalhe=_ref(contato))


def excluir(db, cofre, admin: Admin | None, contato: ContatoManual, motivo: str, ip: str | None = None) -> None:
    ref = _ref(contato)
    db.delete(contato)
    auditoria.registrar(db, cofre, "contato_manual_excluido", admin=admin, ip=ip, detalhe=f"{ref}; {motivo}")


def virou_pedido(db, cofre, lead: Lead) -> bool:
    """Chamado quando chega um pedido pelo site: o cadastro manual com o mesmo CPF dá lugar ao pedido.

    O CPF sozinho não prova quem enviou o formulário: o cadastro só é substituído se o celular ou o
    e-mail também baterem. Se não baterem, ele é mantido e o pedido ganha um alerta para a equipe.
    """
    if not lead.cpf_indice:
        return False
    contato = db.scalars(select(ContatoManual).where(ContatoManual.cpf_indice == lead.cpf_indice)).first()
    if contato is None:
        return False
    confere = any(a and a == b for a, b in (
        (cofre.decifrar(contato.celular_enc), cofre.decifrar(lead.celular_enc)),
        (cofre.decifrar(contato.email_enc), cofre.decifrar(lead.email_enc))))
    if not confere:
        if contato.criado_por:
            aviso = ("Atenção: há um contato cadastrado à mão com o mesmo CPF, mas com celular e e-mail "
                     "diferentes. Confirme a identidade antes de prosseguir.")
            db.add(Nota(lead_id=lead.id, admin_id=contato.criado_por, texto_enc=cofre.cifrar(aviso), em=agora()))
        auditoria.registrar(db, cofre, "contato_manual_divergente", protocolo=lead.protocolo, detalhe=_ref(contato))
        return False
    if contato.criado_por:
        texto = (f"Nota automática: antes deste pedido, a equipe cadastrou o contato à mão em "
                 f"{_quando(contato.criado_em)} (como chegou: {rotulo_origem(contato.origem)}).")
        if contato.contatado_em:
            texto += f" A primeira conversa foi registrada em {_quando(contato.contatado_em)}."
        db.add(Nota(lead_id=lead.id, admin_id=contato.criado_por, texto_enc=cofre.cifrar(texto), em=agora()))
    auditoria.registrar(db, cofre, "contato_manual_virou_pedido", protocolo=lead.protocolo, detalhe=_ref(contato))
    db.delete(contato)
    return True


def prioridade(contato: ContatoManual, momento) -> tuple[str, str]:
    """Mesmas faixas da aba Contatos (servicos.PRIORIDADES)."""
    if contato.contatado_em:
        return "media", "Já contatado: falta o pedido pelo formulário do site"
    if (momento - contato.criado_em).total_seconds() >= 24 * 3600:
        return "urgente", "Cadastrado há mais de 24 horas e ainda sem contato"
    return "alta", "Cadastrado pela equipe: faça o primeiro contato"


def _cpf_mascarado(cpf: str | None) -> str | None:
    if not cpf or len(cpf) != 11:
        return None
    return f"{cpf[:3]}.***.***-{cpf[9:]}"


def _celular_formatado(cel: str | None) -> str | None:
    if not cel or len(cel) != 11:
        return cel
    return f"({cel[:2]}) {cel[2:7]}-{cel[7:]}"


def serializar(contato: ContatoManual, cofre, usuarios: dict[int, str], momento=None) -> dict:
    from . import regras_estaduais
    momento = momento or agora()
    nivel, motivo = prioridade(contato, momento)
    celular = cofre.decifrar(contato.celular_enc)
    return {
        "id": contato.id,
        "tipo": "manual",
        "protocolo": None,
        "nome": cofre.decifrar(contato.nome_enc) or "(sem nome)",
        "cpf_mascarado": _cpf_mascarado(cofre.decifrar(contato.cpf_enc)),
        "criado_em": contato.criado_em.isoformat(),
        "status": None,
        "status_desde": None,
        "valor": None,
        "parcelas": None,
        "celular": _celular_formatado(celular),
        "celular_digitos": celular,
        "email": cofre.decifrar(contato.email_enc),
        "marketing_optin": False,
        "publico_protegido": False,
        "uf_ddd": regras_estaduais.uf_do_celular(celular),
        "prioridade": nivel,
        "prioridade_motivo": motivo,
        "origem": contato.origem,
        "origem_rotulo": rotulo_origem(contato.origem),
        "cadastrado_por": usuarios.get(contato.criado_por),
        "contatado_em": contato.contatado_em.isoformat() if contato.contatado_em else None,
        "contatado_por": usuarios.get(contato.contatado_por),
    }


def listar(db, cofre, momento=None) -> list[dict]:
    momento = momento or agora()
    lista = db.scalars(select(ContatoManual)).all()
    if not lista:
        return []
    usuarios = dict(db.execute(select(Admin.id, Admin.usuario)).all())
    return [serializar(c, cofre, usuarios, momento) for c in lista]


def do_titular(db, cofre, cpf_indice: str, email: str) -> list[ContatoManual]:
    """Cadastros manuais com este CPF e este e-mail (mesma regra dos pedidos em titulares.py)."""
    lista = db.scalars(select(ContatoManual).where(ContatoManual.cpf_indice == cpf_indice)).all()
    return [c for c in lista if (cofre.decifrar(c.email_enc) or "").lower() == (email or "").lower()]


def apagar_vencidos(db, momento) -> int:
    """Rotina diária: cadastro manual que não virou pedido sai no prazo de retenção."""
    return db.execute(delete(ContatoManual).where(ContatoManual.retencao_ate < momento)).rowcount
