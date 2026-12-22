"""Canal do titular dos dados (LGPD, art. 18 e 19): página pública /meus-dados.html.

O que é automático:
  - Cópia dos dados (art. 18, II, e art. 19): link por e-mail, válido 48 h, com os dados de
    todos os pedidos em que CPF e e-mail batem. Pode baixar em JSON.
  - Parar de receber ofertas (revogação do consentimento, art. 8º, § 5º, e art. 18, IX).

Como o link prova quem é a pessoa: ele só é enviado para o e-mail que JÁ consta num pedido com
aquele CPF. Quem digitar o CPF de outra pessoa com o próprio e-mail não recebe nada; a resposta
na tela é sempre a mesma, para não revelar se alguém pediu crédito aqui.

O resto (corrigir, excluir, revisar decisão, dúvidas) e os casos em que CPF e e-mail não batem
viram tarefa na aba Titulares do CRM, com prazo de 15 dias.
"""
from __future__ import annotations

import math
import secrets
import uuid
from datetime import date, timedelta

from sqlalchemy import select

from . import auditoria, contatos
from .config import FAIXAS_RENDA, MOTIVOS_DESISTENCIA, MOTIVOS_NEGATIVA, OCUPACOES, STATUS
from .db import Admin, ContatoManual, Lead, LeadParceiro, Parceiro, SolicitacaoTitular, agora
from .seguranca import novo_token, sha256

TIPOS = {
    "copia": "Cópia dos meus dados",
    "parar_ofertas": "Parar de receber ofertas",
    "outro": "Outro pedido (corrigir, excluir, revisar uma decisão ou tirar dúvida)",
}
ESTADOS = {
    "link_enviado": "Link enviado ao titular",
    "aberta": "Aberta: a equipe responde",
    "sem_correspondencia": "CPF e e-mail não batem: a equipe verifica",
    "concluida": "Concluída",
}
PRAZO_DIAS = 15                 # LGPD, art. 19, II
VALIDADE_LINK = timedelta(hours=48)
MAX_ABERTURAS = 5
_ALFABETO = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"


class LinkInvalido(Exception):
    pass


def _protocolo(db) -> str:
    for _ in range(10):
        codigo = "DT-" + "".join(secrets.choice(_ALFABETO) for _ in range(8))
        if not db.scalar(select(SolicitacaoTitular.id).where(SolicitacaoTitular.protocolo == codigo)):
            return codigo
    raise RuntimeError("Não foi possível gerar protocolo único.")


def _pedidos_do_titular(db, cofre, cpf_indice: str, email: str) -> list[Lead]:
    leads = db.scalars(select(Lead).where(Lead.cpf_indice == cpf_indice, Lead.anonimizado_em.is_(None))).all()
    return [l for l in leads if (cofre.decifrar(l.email_enc) or "").lower() == email.lower()]


def receber(db, cofre, correio, cfg, dados, base_url: str, ip: str | None) -> SolicitacaoTitular:
    """Registra o pedido e manda o que couber. Quem chama responde sempre a mesma coisa."""
    momento = agora()
    indice = cofre.indice(dados.cpf)
    batem = _pedidos_do_titular(db, cofre, indice, dados.email) or contatos.do_titular(db, cofre, indice, dados.email)
    sol = SolicitacaoTitular(
        id=str(uuid.uuid4()), protocolo=_protocolo(db), tipo=dados.tipo, cpf_indice=indice,
        email_enc=cofre.cifrar(dados.email), detalhe_enc=cofre.cifrar(dados.detalhe) if dados.detalhe else None,
        confere=bool(batem), criada_em=momento, prazo_em=momento + timedelta(days=PRAZO_DIAS),
    )
    segredo = None
    if dados.tipo in ("copia", "parar_ofertas") and batem:
        segredo = novo_token(32)
        sol.token_hash = sha256(segredo)
        sol.token_expira_em = momento + VALIDADE_LINK
        sol.estado = "link_enviado"
    elif dados.tipo == "outro":
        sol.estado = "aberta"
    else:
        sol.estado = "sem_correspondencia"
    db.add(sol)
    auditoria.registrar(db, cofre, "titular_solicitou", protocolo=sol.protocolo,
                        detalhe=f"{dados.tipo}; confere={'sim' if batem else 'não'}", ip=ip)
    db.commit()

    # E-mails só depois de gravar. Para o titular, só no endereço que já estava no pedido.
    if segredo:
        link = f"{base_url}/meus-dados.html#t={segredo}"
        if dados.tipo == "copia":
            assunto = "GiroCred: link para ver seus dados"
            corpo = ("Recebemos um pedido para ver os dados que o GiroCred tem sobre você.\n\n"
                     f"Abra o link abaixo em até 48 horas para ver e baixar uma cópia:\n{link}\n\n")
        else:
            assunto = "GiroCred: confirme que não quer mais receber ofertas"
            corpo = ("Recebemos um pedido para parar de enviar ofertas a você.\n\n"
                     f"Abra o link abaixo em até 48 horas e confirme:\n{link}\n\n")
        corpo += (f"Protocolo: {sol.protocolo}\n\nSe não foi você, ignore este e-mail: nada muda sem abrir o link.\n"
                  "Não responda a esta mensagem.\n")
        correio.enviar([dados.email], assunto, corpo)
    elif dados.tipo == "outro" and batem:
        correio.enviar([dados.email], f"GiroCred: recebemos seu pedido {sol.protocolo}",
                       f"Recebemos seu pedido sobre seus dados (protocolo {sol.protocolo}).\n"
                       f"Vamos responder neste e-mail em até {PRAZO_DIAS} dias.\n\nNão responda a esta mensagem.\n")
    if sol.estado in ("aberta", "sem_correspondencia"):
        prazo = (sol.prazo_em.astimezone(_fuso())).strftime("%d/%m/%Y")
        correio.enviar(cfg.emails_titulares, f"GiroCred: pedido de titular {sol.protocolo} (prazo {prazo})",
                       f"Chegou um pedido de titular de dados: {TIPOS[sol.tipo]}.\n"
                       f"Protocolo {sol.protocolo}. Responda até {prazo} (LGPD, art. 19).\n\n"
                       "Os detalhes estão na aba Titulares do CRM.\n")
    return sol


def _fuso():
    from .config import FUSO_BRASILIA
    return FUSO_BRASILIA


def _achar(db, segredo: str | None) -> SolicitacaoTitular:
    if not segredo or len(segredo) > 100:
        raise LinkInvalido()
    sol = db.scalar(select(SolicitacaoTitular).where(SolicitacaoTitular.token_hash == sha256(segredo)))
    if sol is None or sol.token_expira_em is None or sol.token_expira_em <= agora() or sol.aberturas >= MAX_ABERTURAS:
        raise LinkInvalido()
    return sol


def _celular_formatado(cel: str | None) -> str | None:
    return f"({cel[:2]}) {cel[2:7]}-{cel[7:]}" if cel and len(cel) == 11 else cel


def _formatar_data(d) -> str | None:
    return d.astimezone(_fuso()).strftime("%d/%m/%Y %H:%M") if d else None


def copia(db, cofre, sol: SolicitacaoTitular) -> dict:
    email = cofre.decifrar(sol.email_enc) or ""
    pedidos = []
    lista = _pedidos_do_titular(db, cofre, sol.cpf_indice, email)
    indicacoes = dict(db.execute(select(LeadParceiro.lead_id, Parceiro.nome)
                                 .join(Parceiro, Parceiro.id == LeadParceiro.parceiro_id)
                                 .where(LeadParceiro.lead_id.in_([l.id for l in lista] or [""]))).all())
    for l in lista:
        cpf = cofre.decifrar(l.cpf_enc) or ""
        nascimento = cofre.decifrar(l.nascimento_enc)
        motivos = MOTIVOS_DESISTENCIA if l.status == "desistiu" else MOTIVOS_NEGATIVA
        pedidos.append({
            "protocolo": l.protocolo,
            "recebido_em": _formatar_data(l.criado_em),
            "nome": cofre.decifrar(l.nome_enc),
            "cpf": f"{cpf[:3]}.{cpf[3:6]}.{cpf[6:9]}-{cpf[9:]}" if len(cpf) == 11 else None,
            "data_nascimento": date.fromisoformat(nascimento).strftime("%d/%m/%Y") if nascimento else None,
            "celular": _celular_formatado(cofre.decifrar(l.celular_enc)),
            "email": cofre.decifrar(l.email_enc),
            "valor_pedido": l.valor,
            "parcelas": l.parcelas,
            "renda_mensal": FAIXAS_RENDA.get(l.faixa_renda, l.faixa_renda),
            "ocupacao": OCUPACOES.get(l.ocupacao, l.ocupacao),
            "etapa_atual": STATUS.get(l.status, l.status),
            "motivo": motivos.get(l.motivo_negativa) if l.motivo_negativa else None,
            "historico": [{"etapa": STATUS.get(h.para, h.para), "em": _formatar_data(h.em)} for h in l.historico],
            "autorizou_consulta_scr_em": _formatar_data(l.autorizacao_scr_em),
            "scr_consultado_em": _formatar_data(l.scr_consultado_em),
            "declaracao_titular_em": _formatar_data(l.declaracao_titular_em),
            "aceita_ofertas": l.marketing_optin,
            "versao_dos_textos_aceitos": l.versao_textos,
            "dados_guardados_ate": _formatar_data(l.retencao_ate),
            "indicado_por": indicacoes.get(l.id),
        })
    manuais = [{
        "cadastrado_em": _formatar_data(c.criado_em),
        "nome": cofre.decifrar(c.nome_enc),
        "cpf": (lambda v: f"{v[:3]}.{v[3:6]}.{v[6:9]}-{v[9:]}" if len(v) == 11 else None)(cofre.decifrar(c.cpf_enc) or ""),
        "celular": _celular_formatado(cofre.decifrar(c.celular_enc)),
        "email": cofre.decifrar(c.email_enc),
        "como_chegou": contatos.rotulo_origem(c.origem),
        "primeiro_contato_em": _formatar_data(c.contatado_em),
        "dados_guardados_ate": _formatar_data(c.retencao_ate),
    } for c in contatos.do_titular(db, cofre, sol.cpf_indice, email)]
    return {
        "gerado_em": _formatar_data(agora()),
        "protocolo_solicitacao": sol.protocolo,
        "controlador": "GiroCred (razão social e CNPJ no Aviso de Privacidade)",
        "origem_dos_dados": ("Formulário de cotação do site, preenchido por você"
                             + (", e cadastro feito pela equipe quando você falou com a GiroCred." if manuais else ".")),
        "finalidade": ("Analisar o pedido de crédito, entrar em contato sobre ele e cumprir obrigações legais. "
                       "Ofertas só com a sua autorização."),
        "pedidos": pedidos,
        "contatos_cadastrados_pela_equipe": manuais,
        "observacao": ("Esta cópia traz os pedidos feitos com este CPF e este e-mail. Se usou outro e-mail em "
                       "algum pedido, faça uma nova solicitação com ele. Anotações internas da análise não entram "
                       "aqui (LGPD, art. 19, com respeito ao segredo comercial); peça ao encarregado se precisar. "
                       "Registros guardados de pedidos já excluídos também são tratados pelo encarregado, "
                       "após a confirmação da sua identidade."),
    }


def abrir(db, cofre, segredo: str | None, ip: str | None) -> dict:
    sol = _achar(db, segredo)
    sol.aberturas += 1
    if sol.tipo == "copia":
        if sol.estado != "concluida":
            sol.estado = "concluida"
            sol.concluida_em = agora()
        dados = copia(db, cofre, sol)
        auditoria.registrar(db, cofre, "titular_copia_entregue", protocolo=sol.protocolo,
                            detalhe=(f"{len(dados['pedidos'])} pedido(s), "
                                     f"{len(dados['contatos_cadastrados_pela_equipe'])} cadastro(s) manual(is)"), ip=ip)
        db.commit()
        return {"tipo": "copia", "dados": dados}
    email = cofre.decifrar(sol.email_enc) or ""
    pedidos = _pedidos_do_titular(db, cofre, sol.cpf_indice, email)
    manuais = contatos.do_titular(db, cofre, sol.cpf_indice, email)
    db.commit()
    return {"tipo": sol.tipo, "protocolo": sol.protocolo, "pedidos": len(pedidos), "contatos": len(manuais),
            "ja_feito": sol.estado == "concluida"}


def confirmar_parar_ofertas(db, cofre, segredo: str | None, ip: str | None) -> dict:
    sol = _achar(db, segredo)
    if sol.tipo != "parar_ofertas":
        raise LinkInvalido()
    email = cofre.decifrar(sol.email_enc) or ""
    pedidos = _pedidos_do_titular(db, cofre, sol.cpf_indice, email)
    for l in pedidos:
        l.marketing_optin = False
    # Um contato cadastrado à mão existe só para a equipe ligar: quem pede para parar sai dessa lista.
    manuais = contatos.do_titular(db, cofre, sol.cpf_indice, email)
    for c in manuais:
        contatos.excluir(db, cofre, None, c, "o titular pediu para não receber mais ofertas", ip)
    sol.estado = "concluida"
    sol.concluida_em = agora()
    sol.token_hash = None            # link usado: não serve mais
    auditoria.registrar(db, cofre, "titular_parou_ofertas", protocolo=sol.protocolo,
                        detalhe=f"{len(pedidos)} pedido(s), {len(manuais)} cadastro(s) manual(is) apagado(s)", ip=ip)
    db.commit()
    return {"pedidos": len(pedidos), "contatos": len(manuais)}


# ------------------------------------------------------------------- no CRM

def listar(db, cofre) -> list[dict]:
    momento = agora()
    sols = db.scalars(select(SolicitacaoTitular).order_by(SolicitacaoTitular.criada_em.desc()).limit(300)).all()
    indices = {s.cpf_indice for s in sols if s.cpf_indice}
    protocolos = {}
    if indices:
        for indice, protocolo in db.execute(select(Lead.cpf_indice, Lead.protocolo)
                                            .where(Lead.cpf_indice.in_(indices), Lead.anonimizado_em.is_(None))):
            protocolos.setdefault(indice, []).append(protocolo)
    manuais = {}
    if indices:
        for (indice,) in db.execute(select(ContatoManual.cpf_indice).where(ContatoManual.cpf_indice.in_(indices))):
            manuais[indice] = manuais.get(indice, 0) + 1
    nomes = dict(db.execute(select(Admin.id, Admin.usuario)).all())
    saida = []
    for s in sols:
        saida.append({
            "id": s.id, "protocolo": s.protocolo, "tipo": s.tipo, "tipo_rotulo": TIPOS.get(s.tipo, s.tipo),
            "estado": s.estado, "estado_rotulo": ESTADOS.get(s.estado, s.estado),
            "criada_em": s.criada_em.isoformat(), "prazo_em": s.prazo_em.isoformat(),
            "dias_restantes": (math.ceil((s.prazo_em - momento).total_seconds() / 86400)
                               if s.estado in ("aberta", "sem_correspondencia") else None),
            "email": cofre.decifrar(s.email_enc), "detalhe": cofre.decifrar(s.detalhe_enc),
            "confere": s.confere, "pedidos": protocolos.get(s.cpf_indice, []),
            "contatos_manuais": manuais.get(s.cpf_indice, 0),
            "concluida_em": s.concluida_em.isoformat() if s.concluida_em else None,
            "concluida_por": nomes.get(s.concluida_por), "resposta": cofre.decifrar(s.resposta_enc),
        })
    return saida


def pendentes(db) -> int:
    return len(db.scalars(select(SolicitacaoTitular.id)
                          .where(SolicitacaoTitular.estado.in_(("aberta", "sem_correspondencia")))).all())


def concluir(db, cofre, admin, sol: SolicitacaoTitular, resposta: str, ip: str | None) -> None:
    if sol.estado not in ("aberta", "sem_correspondencia"):
        raise ValueError("Esta solicitação não está aberta.")
    sol.estado = "concluida"
    sol.concluida_em = agora()
    sol.concluida_por = admin.id
    sol.resposta_enc = cofre.cifrar(resposta)
    auditoria.registrar(db, cofre, "titular_respondido", admin=admin, protocolo=sol.protocolo, ip=ip)


def limpar(db, cfg, momento=None) -> int:
    """Rotina diária: links vencidos deixam de existir; pedidos antigos saem no prazo da auditoria."""
    from sqlalchemy import delete, update
    momento = momento or agora()
    db.execute(update(SolicitacaoTitular).where(SolicitacaoTitular.token_expira_em <= momento,
                                                SolicitacaoTitular.token_hash.is_not(None))
               .values(token_hash=None))
    return db.execute(delete(SolicitacaoTitular).where(
        SolicitacaoTitular.criada_em < momento - timedelta(days=cfg.retencao_auditoria_dias))).rowcount
