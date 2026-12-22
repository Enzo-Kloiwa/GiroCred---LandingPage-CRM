"""Regras de negócio dos leads: criar, listar, mudar status, notas, exclusão e expurgo."""
from __future__ import annotations

import secrets
import uuid
from datetime import date, datetime, timedelta

from sqlalchemy import delete, func, select

from . import auditoria, contatos, parceiros, regras_estaduais
from .config import (FAIXAS_RENDA, MOTIVOS_DESISTENCIA, MOTIVOS_NEGATIVA, MOTIVOS_POR_STATUS, OCUPACOES, ORIGENS_CONTATO,
                     STATUS, STATUS_EM_ANDAMENTO, STATUS_ENCERRADOS, STATUS_INICIAL, TRANSICOES)
from .db import (Admin, Auditoria, AutorizacaoSCR, EventoLimite, HistoricoStatus, Lead, Nota,
                 RegistroAcesso, Sessao, agora)
from .validacao import idade_em

_ALFABETO = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # sem 0/O e 1/I para evitar confusão


class RegraViolada(ValueError):
    """Pedido válido no formato, mas que quebra uma regra de negócio."""


def _novo_protocolo(db) -> str:
    for _ in range(10):
        codigo = "GC-" + "".join(secrets.choice(_ALFABETO) for _ in range(8))
        if not db.scalar(select(Lead.id).where(Lead.protocolo == codigo)):
            return codigo
    raise RuntimeError("Não foi possível gerar protocolo único.")


def cotacoes_recentes_do_cpf(db, cofre, cpf_indice: str, email: str) -> tuple[int, int]:
    """Pedidos das últimas 24 h com este CPF: (todos, só os com este mesmo e-mail).

    O limite diário vale para o par CPF + e-mail; o total só por CPF tem um teto maior.
    """
    limite = agora() - timedelta(hours=24)
    cifrados = db.scalars(select(Lead.email_enc).where(
        Lead.cpf_indice == cpf_indice, Lead.criado_em >= limite)).all()
    mesmo_email = sum(1 for c in cifrados if c and cofre.decifrar(c) == email)
    return len(cifrados), mesmo_email


def criar_lead(db, cofre, cfg, dados, ip: str | None, ua: str | None) -> str:
    momento = agora()
    lead = Lead(
        id=str(uuid.uuid4()),
        protocolo=_novo_protocolo(db),
        criado_em=momento,
        status=STATUS_INICIAL,
        status_desde=momento,
        valor=dados.valor,
        parcelas=dados.parcelas,
        faixa_renda=dados.faixa_renda,
        ocupacao=dados.ocupacao,
        nome_enc=cofre.cifrar(dados.nome),
        cpf_enc=cofre.cifrar(dados.cpf),
        cpf_indice=cofre.indice(dados.cpf),
        nascimento_enc=cofre.cifrar(dados.data_nascimento.isoformat()),
        celular_enc=cofre.cifrar(dados.celular),
        email_enc=cofre.cifrar(dados.email),
        marketing_optin=dados.marketing_optin,
        autorizacao_scr_em=momento,
        declaracao_titular_em=momento,
        versao_textos=dados.versao_textos,
        origem_ip_enc=cofre.cifrar(ip) if ip else None,
        origem_ua_enc=cofre.cifrar((ua or "")[:200]) if ua else None,
        retencao_ate=momento + timedelta(days=cfg.retencao_leads_dias),
    )
    lead.historico.append(HistoricoStatus(de=None, para=STATUS_INICIAL, em=momento))
    db.add(lead)
    db.flush()
    parceiro = parceiros.atribuir(db, lead.id, getattr(dados, "parceiro", None))
    auditoria.registrar(db, cofre, "lead_recebido", protocolo=lead.protocolo, ip=ip,
                        detalhe=f"indicado por {parceiro.nome} ({parceiro.codigo})" if parceiro else None)
    contatos.virou_pedido(db, cofre, lead)
    return lead.protocolo


# ----------------------------------------------------------------- formatação

def _cpf_mascarado(cpf: str | None) -> str | None:
    if not cpf or len(cpf) != 11:
        return None
    return f"{cpf[:3]}.***.***-{cpf[9:]}"


def _cpf_formatado(cpf: str) -> str:
    return f"{cpf[:3]}.{cpf[3:6]}.{cpf[6:9]}-{cpf[9:]}"


def _celular_formatado(cel: str | None) -> str | None:
    if not cel or len(cel) != 11:
        return cel
    return f"({cel[:2]}) {cel[2:7]}-{cel[7:]}"


def _iso(dt):
    return dt.isoformat() if dt else None


def _usuarios(db, ids) -> dict[int, str]:
    ids = {i for i in ids if i}
    if not ids:
        return {}
    return dict(db.execute(select(Admin.id, Admin.usuario).where(Admin.id.in_(ids))).all())


# Ações da auditoria que mudam o que aparece no quadro do CRM.
ACOES_DO_QUADRO = ("lead_recebido", "mudar_status", "corrigir_dados", "anonimizar_lead", "expurgo",
                   "registrar_consulta_scr")


def versao_quadro(db) -> str:
    """Identificador que muda sempre que o quadro muda. Não contém dado pessoal."""
    ultimo = db.scalar(select(func.max(Auditoria.id)).where(Auditoria.acao.in_(ACOES_DO_QUADRO))) or 0
    ativos = db.scalar(select(func.count(Lead.id)).where(Lead.anonimizado_em.is_(None))) or 0
    return f"{ativos}.{ultimo}"


def listar_leads(db, cofre) -> list[dict]:
    leads = db.scalars(select(Lead).where(Lead.anonimizado_em.is_(None)).order_by(Lead.criado_em.desc())).all()
    repetidos = dict(db.execute(
        select(Lead.cpf_indice, func.count(Lead.id))
        .where(Lead.anonimizado_em.is_(None), Lead.cpf_indice.is_not(None))
        .group_by(Lead.cpf_indice)
    ).all())
    indicados = parceiros.nomes_dos_pedidos_ativos(db)
    saida = []
    for l in leads:
        saida.append({
            "id": l.id,
            "protocolo": l.protocolo,
            "nome": cofre.decifrar(l.nome_enc) or "(sem nome)",
            "valor": l.valor,
            "parcelas": l.parcelas,
            "faixa_renda": l.faixa_renda,
            "ocupacao": l.ocupacao,
            "status": l.status,
            "criado_em": _iso(l.criado_em),
            "status_desde": _iso(l.status_desde),
            "marketing_optin": l.marketing_optin,
            "retencao_ate": _iso(l.retencao_ate),
            "repetido": repetidos.get(l.cpf_indice, 0) > 1,
            "parceiro": indicados.get(l.id),
        })
    return saida


def obter_lead(db, lead_id: str) -> Lead | None:
    try:
        uuid.UUID(lead_id)
    except (ValueError, AttributeError, TypeError):
        return None
    lead = db.get(Lead, lead_id)
    if lead is None or lead.anonimizado_em is not None:
        return None
    return lead


def detalhe_lead(db, cofre, lead: Lead) -> dict:
    nascimento = cofre.decifrar(lead.nascimento_enc)
    idade = idade_em(date.fromisoformat(nascimento)) if nascimento else None
    celular = cofre.decifrar(lead.celular_enc)
    uf = regras_estaduais.uf_do_celular(celular)
    # Público protegido por leis estaduais e pelo Estatuto da Pessoa Idosa
    protegido = (idade is not None and idade >= 60) or lead.ocupacao == "aposentado"
    nomes = _usuarios(db, [h.admin_id for h in lead.historico] + [n.admin_id for n in lead.notas])
    indicacao = parceiros.do_lead(db, lead.id)
    return {
        "id": lead.id,
        "protocolo": lead.protocolo,
        "status": lead.status,
        "status_desde": _iso(lead.status_desde),
        "criado_em": _iso(lead.criado_em),
        "valor": lead.valor,
        "parcelas": lead.parcelas,
        "faixa_renda": lead.faixa_renda,
        "ocupacao": lead.ocupacao,
        "nome": cofre.decifrar(lead.nome_enc),
        "cpf_mascarado": _cpf_mascarado(cofre.decifrar(lead.cpf_enc)),
        "nascimento": "/".join(reversed(nascimento.split("-"))) if nascimento else None,
        "idade": idade,
        "celular": _celular_formatado(celular),
        "uf_ddd": uf,
        "uf_nome": regras_estaduais.UF_NOME.get(uf) if uf else None,
        "publico_protegido": protegido,
        "regras_estaduais": regras_estaduais.alertas(uf) if protegido else [],
        "email": cofre.decifrar(lead.email_enc),
        "marketing_optin": lead.marketing_optin,
        "autorizacao_scr_em": _iso(lead.autorizacao_scr_em),
        "declaracao_titular_em": _iso(lead.declaracao_titular_em),
        "versao_textos": lead.versao_textos,
        "scr_consultado_em": _iso(lead.scr_consultado_em),
        "motivo_negativa": lead.motivo_negativa,
        "motivo": lead.motivo_negativa,
        "retencao_ate": _iso(lead.retencao_ate),
        "parceiro": {"nome": indicacao.nome, "codigo": indicacao.codigo, "ativo": indicacao.ativo} if indicacao else None,
        "historico": [
            {"de": h.de, "para": h.para, "motivo": h.motivo, "em": _iso(h.em),
             "por": nomes.get(h.admin_id) if h.admin_id else "formulário do site"}
            for h in lead.historico
        ],
        "notas": [
            {"texto": cofre.decifrar(n.texto_enc), "em": _iso(n.em), "por": nomes.get(n.admin_id)}
            for n in lead.notas
        ],
    }


def cpf_completo(cofre, lead: Lead) -> str | None:
    cpf = cofre.decifrar(lead.cpf_enc)
    return _cpf_formatado(cpf) if cpf else None


# ------------------------------------------------------------------- ações

def mudar_status(db, cofre, cfg, lead: Lead, admin: Admin, dados, ip: str | None) -> None:
    if dados.status == lead.status:
        raise RegraViolada("O pedido já está nesse status.")
    if dados.status not in TRANSICOES.get(lead.status, ()):
        if dados.status == "contratado":
            raise RegraViolada("Para marcar como Contratado, aprove o pedido antes.")
        raise RegraViolada(f"Não dá para ir de {STATUS[lead.status]} para {STATUS[dados.status]}.")
    motivos = MOTIVOS_POR_STATUS.get(dados.status)
    if motivos is not None:
        nome = "da negativa" if dados.status == "negado" else "da desistência"
        if not dados.motivo:
            raise RegraViolada(f"Escolha o motivo {nome}.")
        if dados.motivo not in motivos:
            raise RegraViolada(f"Esse motivo não serve para {STATUS[dados.status]}.")
        if dados.motivo == "outro" and not dados.observacao:
            raise RegraViolada("Descreva o motivo na observação.")
    elif dados.motivo:
        raise RegraViolada("Motivo só se aplica a negativa ou desistência.")

    momento = agora()
    anterior = lead.status
    lead.status = dados.status
    lead.status_desde = momento
    # A coluna guarda o motivo do encerramento (negativa ou desistência).
    lead.motivo_negativa = dados.motivo if motivos is not None else None
    if dados.status == "contratado":
        # O pedido virou contrato: guarda a origem (autorizações, proposta) por mais tempo.
        lead.retencao_ate = max(lead.retencao_ate, momento + timedelta(days=cfg.retencao_contratados_dias))
    lead.historico.append(HistoricoStatus(de=anterior, para=dados.status, motivo=dados.motivo,
                                          admin_id=admin.id, em=momento))
    if dados.observacao:
        lead.notas.append(Nota(admin_id=admin.id, texto_enc=cofre.cifrar(dados.observacao), em=momento))
    auditoria.registrar(db, cofre, "mudar_status", admin=admin, protocolo=lead.protocolo,
                        detalhe=f"{anterior} -> {dados.status}" + (f" ({dados.motivo})" if dados.motivo else ""),
                        ip=ip)


def adicionar_nota(db, cofre, lead: Lead, admin: Admin, texto: str, ip: str | None) -> None:
    lead.notas.append(Nota(admin_id=admin.id, texto_enc=cofre.cifrar(texto), em=agora()))
    auditoria.registrar(db, cofre, "adicionar_nota", admin=admin, protocolo=lead.protocolo, ip=ip)


ROTULOS_CAMPOS = {"nome": "nome", "celular": "celular", "email": "e-mail"}


def corrigir_dado(db, cofre, lead: Lead, admin: Admin, campo: str, valor: str, ip: str | None) -> None:
    """Corrige um dado de contato a pedido do titular. O valor antigo não é guardado."""
    setattr(lead, f"{campo}_enc", cofre.cifrar(valor))
    lead.notas.append(Nota(admin_id=admin.id, em=agora(),
                           texto_enc=cofre.cifrar(f"Dado corrigido a pedido do titular: {ROTULOS_CAMPOS[campo]}.")))
    auditoria.registrar(db, cofre, "corrigir_dados", admin=admin, protocolo=lead.protocolo, detalhe=campo, ip=ip)


def registrar_consulta_scr(db, cofre, lead: Lead, admin: Admin, ip: str | None) -> None:
    lead.scr_consultado_em = agora()
    auditoria.registrar(db, cofre, "registrar_consulta_scr", admin=admin, protocolo=lead.protocolo, ip=ip)


def anonimizar(db, cofre, lead: Lead, motivo: str, admin: Admin | None = None, ip: str | None = None) -> None:
    """Apaga os dados pessoais e mantém só números para estatística (LGPD, art. 12 e 16).

    Se o SCR foi consultado, a prova da autorização vai para outra tabela e fica guardada
    por 5 anos após a última consulta (Resolução CMN nº 5.037/2022, art. 12, § 3º).
    """
    momento = agora()
    if lead.scr_consultado_em and lead.autorizacao_scr_em:
        db.add(AutorizacaoSCR(
            protocolo=lead.protocolo,
            nome_enc=lead.nome_enc,
            cpf_enc=lead.cpf_enc,
            cpf_indice=lead.cpf_indice,
            autorizada_em=lead.autorizacao_scr_em,
            versao_textos=lead.versao_textos,
            ip_enc=lead.origem_ip_enc,
            ultima_consulta_em=lead.scr_consultado_em,
            guardar_ate=lead.scr_consultado_em + timedelta(days=5 * 365 + 2),
        ))
    lead.nome_enc = lead.cpf_enc = lead.cpf_indice = None
    lead.nascimento_enc = lead.celular_enc = lead.email_enc = None
    lead.origem_ip_enc = lead.origem_ua_enc = None
    lead.marketing_optin = False
    lead.notas.clear()
    lead.anonimizado_em = momento
    auditoria.registrar(db, cofre, "anonimizar_lead", admin=admin, protocolo=lead.protocolo,
                        detalhe=motivo, ip=ip)


def notificar_novo_pedido(correio, cfg, protocolo: str, valor: int, parcelas: int, momento=None) -> bool:
    """Avisa a equipe por e-mail. Sem nome, CPF, contato nem link do CRM (e-mail não é canal seguro)."""
    if not cfg.emails_notificacao:
        return False
    from .config import FUSO_BRASILIA
    hora = (momento or agora()).astimezone(FUSO_BRASILIA).strftime("%d/%m/%Y às %H:%M")
    valor_fmt = "R$ " + f"{valor:,}".replace(",", ".")
    texto = (f"Chegou um pedido de cotação novo no GiroCred.\n\n"
             f"Protocolo: {protocolo}\nValor: {valor_fmt} em {parcelas} parcelas\n"
             f"Recebido em: {hora} (horário de Brasília)\n\n"
             "Abra o CRM para ver o pedido. Por segurança, este e-mail não traz nome, CPF nem contato do "
             "cliente, e nem o endereço do CRM: use o aplicativo instalado ou o endereço que você guardou.\n")
    return correio.enviar(cfg.emails_notificacao, f"Pedido novo {protocolo}: {valor_fmt} em {parcelas}x", texto)


def expurgar(db, cofre, cfg) -> dict:
    """Rotina de retenção: rode uma vez por dia (agendador do sistema)."""
    from . import equipe, estatisticas, titulares
    momento = agora()
    vencidos = db.scalars(select(Lead).where(Lead.anonimizado_em.is_(None), Lead.retencao_ate < momento)).all()
    for lead in vencidos:
        anonimizar(db, cofre, lead, "prazo de retenção vencido")
    manuais = contatos.apagar_vencidos(db, momento)
    autorizacoes = db.execute(delete(AutorizacaoSCR).where(AutorizacaoSCR.guardar_ate < momento)).rowcount
    registros = db.execute(delete(RegistroAcesso).where(
        RegistroAcesso.em < momento - timedelta(days=cfg.retencao_registros_dias))).rowcount
    sessoes = db.execute(delete(Sessao).where(Sessao.expira_em < momento)).rowcount
    db.execute(delete(EventoLimite).where(EventoLimite.em < momento - timedelta(days=1)))
    estatisticas.apagar_marcas_antigas(db, momento)
    equipe.limpar(db, momento)
    titulares.limpar(db, cfg, momento)
    auditoria_antiga = db.execute(delete(Auditoria).where(
        Auditoria.em < momento - timedelta(days=cfg.retencao_auditoria_dias))).rowcount
    if vencidos or manuais or autorizacoes or registros or auditoria_antiga:
        auditoria.registrar(db, cofre, "expurgo",
                            detalhe=(f"leads={len(vencidos)} contatos_manuais={manuais} autorizacoes={autorizacoes} "
                                     f"registros={registros} auditoria={auditoria_antiga}"))
    return {"leads_anonimizados": len(vencidos), "contatos_manuais_apagados": manuais,
            "autorizacoes_scr_apagadas": autorizacoes, "registros_apagados": registros, "sessoes_apagadas": sessoes}


def rotulos() -> dict:
    return {
        "status": STATUS,
        "transicoes": {s: list(v) for s, v in TRANSICOES.items()},
        "em_andamento": list(STATUS_EM_ANDAMENTO),
        "encerrados": list(STATUS_ENCERRADOS),
        "motivos": MOTIVOS_NEGATIVA,
        "motivos_desistencia": MOTIVOS_DESISTENCIA,
        "faixas": FAIXAS_RENDA,
        "ocupacoes": OCUPACOES,
        "prioridades": {k: v[0] for k, v in PRIORIDADES.items()},
        "origens_contato": ORIGENS_CONTATO,
    }


# --------------------------------------------------------------- contatos

# Ordem de prioridade da aba Contatos: (rótulo, explicação curta). A ordem do dicionário é a
# ordem na tela.
PRIORIDADES = {
    "urgente": ("Urgente", "Responder hoje"),
    "alta": ("Alta", "Responder rápido"),
    "media": ("Média", "Em andamento"),
    "futuro": ("Contato futuro", "Aceita receber ofertas"),
    "cliente": ("Cliente", "Contrato fechado"),
    "sem_ofertas": ("Não ofertar", "Sem autorização para ofertas"),
}
_ORDEM_PRIORIDADE = {k: i for i, k in enumerate(PRIORIDADES)}


def prioridade(lead: Lead, momento) -> tuple[str, str]:
    """Nível e motivo da prioridade de contato. Regras simples e explicáveis para a equipe."""
    horas_na_etapa = (momento - lead.status_desde).total_seconds() / 3600
    dias_para_vencer = (lead.retencao_ate - momento).total_seconds() / 86400
    if lead.status in STATUS_EM_ANDAMENTO and dias_para_vencer <= 7:
        return "urgente", "Dados vencem em até 7 dias"
    if lead.status == "esperando":
        if horas_na_etapa >= 24:
            return "urgente", "Esperando resposta há mais de 24 horas"
        return "alta", "Pedido novo: quem responde primeiro fecha mais"
    if lead.status == "aprovado":
        if horas_na_etapa >= 72:
            return "urgente", "Aprovado há mais de 3 dias e sem contrato"
        return "alta", "Aprovado: falta fechar o contrato"
    if lead.status == "em_analise":
        if horas_na_etapa >= 72:
            return "alta", "Em análise há mais de 3 dias"
        return "media", "Em análise"
    if lead.status == "contratado":
        return "cliente", "Contrato fechado"
    if lead.marketing_optin:
        return "futuro", "Pediu para receber ofertas"
    return "sem_ofertas", "Não autorizou ofertas: só responda se ele procurar"


def listar_contatos(db, cofre) -> list[dict]:
    """Pedidos ativos e contatos cadastrados à mão, do mais urgente para o menos urgente."""
    momento = agora()
    leads = db.scalars(select(Lead).where(Lead.anonimizado_em.is_(None))).all()
    saida = []
    for l in leads:
        nivel, motivo = prioridade(l, momento)
        nascimento = cofre.decifrar(l.nascimento_enc)
        idade = idade_em(date.fromisoformat(nascimento)) if nascimento else None
        celular = cofre.decifrar(l.celular_enc)
        saida.append({
            "id": l.id,
            "tipo": "pedido",
            "protocolo": l.protocolo,
            "nome": cofre.decifrar(l.nome_enc) or "(sem nome)",
            "criado_em": _iso(l.criado_em),
            "status": l.status,
            "status_desde": _iso(l.status_desde),
            "valor": l.valor,
            "parcelas": l.parcelas,
            "celular": _celular_formatado(celular),
            "celular_digitos": celular,
            "email": cofre.decifrar(l.email_enc),
            "marketing_optin": l.marketing_optin,
            "publico_protegido": (idade is not None and idade >= 60) or l.ocupacao == "aposentado",
            "uf_ddd": regras_estaduais.uf_do_celular(celular),
            "prioridade": nivel,
            "prioridade_motivo": motivo,
        })
    saida += contatos.listar(db, cofre, momento)

    # Mais urgente primeiro; dentro do nível, quem espera há mais tempo primeiro (nos pedidos
    # encerrados, os mais recentes primeiro).
    def chave(item):
        ts = datetime.fromisoformat(item["criado_em"]).timestamp()
        esperando = item["tipo"] == "manual" or item["status"] in STATUS_EM_ANDAMENTO
        return (_ORDEM_PRIORIDADE[item["prioridade"]], ts if esperando else -ts)
    saida.sort(key=chave)
    return saida
