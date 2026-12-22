"""Parceiros que indicam clientes por um link (um botão no site deles).

Como funciona:
- Cada parceiro tem um código público de 8 letras e números. O link dele é <site>/p/<código>.
- Quem clica cai no formulário de cotação (/?parceiro=<código>#cotacao). O site manda o código
  junto com a cotação e o pedido fica marcado como indicação daquele parceiro.
- O clique é contado de forma anônima, como as visitas: marca HMAC com o sal do dia, sem cookie.
- Código inválido, desconhecido ou de parceiro desativado: o visitante chega ao formulário do
  mesmo jeito, mas nada é contado nem marcado.

O código NÃO é chave de API nem senha: ele fica visível na página do parceiro e não dá acesso a
nada. Por isso mesmo, quem copiar o link de um parceiro "indica" em nome dele. A remuneração do
parceiro deve se basear em contratos fechados, nunca em cliques ou pedidos.
"""
from __future__ import annotations

import hashlib
import hmac
import html
import re
import secrets
from datetime import date, timedelta

from sqlalchemy import func, select

from . import auditoria
from .db import (Admin, CliqueParceiroDia, HistoricoStatus, Lead, LeadParceiro, MarcaParceiroDia, Parceiro,
                 SalVisita, agora)
from .estatisticas import _insert, dia_local, meia_noite

ALFABETO = "abcdefghjkmnpqrstuvwxyz23456789"    # sem i, l, o, 0 e 1 (fáceis de confundir)
TAMANHO = 8
PADRAO = re.compile(r"^[a-hjkmnp-z2-9]{8}$")
PERIODOS = (7, 30, 90, 365)
LIMITE_CLIQUES_IP_HORA = 30                      # acima disso o visitante passa, mas não conta
TEXTO_BOTAO = "Fazer cotação na GiroCred"
ESTILO_BOTAO = ("display:inline-block;padding:14px 28px;border-radius:999px;background:#000;color:#fff;"
                "font:600 16px/1.2 system-ui,-apple-system,'Segoe UI',Roboto,Arial,sans-serif;"
                "text-decoration:none")


class NomeRepetido(ValueError):
    """Já existe parceiro ativo com esse nome."""


def codigo_valido(codigo) -> bool:
    return isinstance(codigo, str) and PADRAO.fullmatch(codigo) is not None


def _novo_codigo(db) -> str:
    for _ in range(20):
        codigo = "".join(secrets.choice(ALFABETO) for _ in range(TAMANHO))
        if not db.scalar(select(Parceiro.id).where(Parceiro.codigo == codigo)):
            return codigo
    raise RuntimeError("Não foi possível gerar um código de parceiro único.")


def link(base: str, codigo: str) -> str:
    return f"{base.rstrip('/')}/p/{codigo}"


def botao_html(url: str) -> str:
    """Botão pronto para o parceiro colar no site dele: um link comum, sem script e sem imagem
    nossa (nada do site do parceiro chega até nós antes do clique)."""
    return (f'<a href="{html.escape(url, quote=True)}" target="_blank" rel="noopener" '
            f'style="{ESTILO_BOTAO}">{TEXTO_BOTAO}</a>')


def _ativo_com_nome(db, nome: str, exceto: int | None = None) -> bool:
    consulta = select(Parceiro.id).where(Parceiro.ativo.is_(True), func.lower(Parceiro.nome) == nome.lower())
    if exceto is not None:
        consulta = consulta.where(Parceiro.id != exceto)
    return db.scalar(consulta) is not None


def criar(db, cofre, admin: Admin, nome: str, ip: str | None) -> Parceiro:
    if _ativo_com_nome(db, nome):
        raise NomeRepetido(nome)
    parceiro = Parceiro(codigo=_novo_codigo(db), nome=nome, ativo=True, criado_por=admin.id, criado_em=agora())
    db.add(parceiro)
    db.flush()
    auditoria.registrar(db, cofre, "parceiro_criado", admin=admin, detalhe=f"{nome} ({parceiro.codigo})", ip=ip)
    return parceiro


def desativar(db, cofre, admin: Admin, parceiro: Parceiro, ip: str | None) -> None:
    """O link para de marcar pedidos na hora (o visitante ainda chega ao formulário)."""
    if parceiro.ativo:
        parceiro.ativo = False
        parceiro.desativado_em = agora()
        auditoria.registrar(db, cofre, "parceiro_desativado", admin=admin,
                            detalhe=f"{parceiro.nome} ({parceiro.codigo})", ip=ip)


def reativar(db, cofre, admin: Admin, parceiro: Parceiro, ip: str | None) -> None:
    if not parceiro.ativo:
        if _ativo_com_nome(db, parceiro.nome, exceto=parceiro.id):
            raise NomeRepetido(parceiro.nome)
        parceiro.ativo = True
        parceiro.desativado_em = None
        auditoria.registrar(db, cofre, "parceiro_reativado", admin=admin,
                            detalhe=f"{parceiro.nome} ({parceiro.codigo})", ip=ip)


def ativo_por_codigo(db, codigo) -> Parceiro | None:
    if not codigo_valido(codigo):
        return None
    parceiro = db.scalar(select(Parceiro).where(Parceiro.codigo == codigo))
    return parceiro if parceiro is not None and parceiro.ativo else None


def registrar_clique(db, parceiro_id: int, ip: str, ua: str, momento=None) -> None:
    """Conta um clique e, se for o primeiro do dia desta pessoa neste link, uma pessoa."""
    insert = _insert(db)
    dia = dia_local(momento or agora())
    db.execute(insert(SalVisita).values(dia=dia, sal=secrets.token_hex(32))
               .on_conflict_do_nothing(index_elements=["dia"]))
    sal = db.scalar(select(SalVisita.sal).where(SalVisita.dia == dia))
    marca = hmac.new(sal.encode(), f"parceiro|{parceiro_id}|{ip}|{ua}".encode(), hashlib.sha256).hexdigest()
    nova = db.execute(insert(MarcaParceiroDia).values(dia=dia, parceiro_id=parceiro_id, marca=marca)
                      .on_conflict_do_nothing(index_elements=["dia", "parceiro_id", "marca"])
                      .returning(MarcaParceiroDia.id)).first() is not None
    soma = insert(CliqueParceiroDia).values(dia=dia, parceiro_id=parceiro_id, cliques=1, pessoas=1 if nova else 0)
    db.execute(soma.on_conflict_do_update(index_elements=["dia", "parceiro_id"], set_={
        "cliques": CliqueParceiroDia.cliques + 1,
        "pessoas": CliqueParceiroDia.pessoas + soma.excluded.pessoas,
    }))
    db.commit()


def atribuir(db, lead_id: str, codigo) -> Parceiro | None:
    """Marca o pedido como indicação do parceiro, se o código for de um parceiro ativo."""
    parceiro = ativo_por_codigo(db, codigo)
    if parceiro is not None:
        db.add(LeadParceiro(lead_id=lead_id, parceiro_id=parceiro.id, em=agora()))
    return parceiro


def do_lead(db, lead_id: str) -> Parceiro | None:
    return db.scalar(select(Parceiro).join(LeadParceiro, LeadParceiro.parceiro_id == Parceiro.id)
                     .where(LeadParceiro.lead_id == lead_id))


def nomes_dos_pedidos_ativos(db) -> dict[str, str]:
    """{lead_id: nome do parceiro} dos pedidos que ainda estão no funil."""
    return dict(db.execute(
        select(LeadParceiro.lead_id, Parceiro.nome)
        .join(Parceiro, Parceiro.id == LeadParceiro.parceiro_id)
        .join(Lead, Lead.id == LeadParceiro.lead_id)
        .where(Lead.anonimizado_em.is_(None))).all())


def serializar(parceiro: Parceiro, base: str, criador: str | None = None) -> dict:
    url = link(base, parceiro.codigo)
    return {
        "id": parceiro.id,
        "nome": parceiro.nome,
        "codigo": parceiro.codigo,
        "ativo": parceiro.ativo,
        "criado_em": parceiro.criado_em.isoformat() if parceiro.criado_em else None,
        "criado_por": criador,
        "desativado_em": parceiro.desativado_em.isoformat() if parceiro.desativado_em else None,
        "link": url,
        "botao": botao_html(url),
    }


def numeros(db, de: date, ate: date, base: str) -> dict:
    """Parceiros com cliques, pedidos, aprovados e contratados do período [de, ate].

    Mesma regra dos indicadores: aprovados e contratados contam pela data em que o pedido entrou
    na etapa, uma vez por pedido no período.
    """
    inicio, fim = meia_noite(de), meia_noite(ate + timedelta(days=1))

    cliques = {pid: (c or 0, p or 0) for pid, c, p in db.execute(
        select(CliqueParceiroDia.parceiro_id, func.sum(CliqueParceiroDia.cliques), func.sum(CliqueParceiroDia.pessoas))
        .where(CliqueParceiroDia.dia >= de, CliqueParceiroDia.dia <= ate)
        .group_by(CliqueParceiroDia.parceiro_id))}
    pedidos = dict(db.execute(
        select(LeadParceiro.parceiro_id, func.count(LeadParceiro.lead_id))
        .join(Lead, Lead.id == LeadParceiro.lead_id)
        .where(Lead.criado_em >= inicio, Lead.criado_em < fim)
        .group_by(LeadParceiro.parceiro_id)).all())
    desfechos = {}
    for pid, para, n in db.execute(
            select(LeadParceiro.parceiro_id, HistoricoStatus.para, func.count(func.distinct(HistoricoStatus.lead_id)))
            .join(HistoricoStatus, HistoricoStatus.lead_id == LeadParceiro.lead_id)
            .where(HistoricoStatus.para.in_(("aprovado", "contratado")),
                   HistoricoStatus.em >= inicio, HistoricoStatus.em < fim)
            .group_by(LeadParceiro.parceiro_id, HistoricoStatus.para)):
        desfechos[(pid, para)] = n

    lista = db.scalars(select(Parceiro).order_by(Parceiro.ativo.desc(), Parceiro.nome)).all()
    criadores = dict(db.execute(select(Admin.id, Admin.usuario)
                                .where(Admin.id.in_({p.criado_por for p in lista if p.criado_por} or {0}))).all())
    saida = []
    for p in lista:
        c, pessoas = cliques.get(p.id, (0, 0))
        saida.append({
            **serializar(p, base, criadores.get(p.criado_por)),
            "cliques": int(c),
            "pessoas": int(pessoas),
            "pedidos": pedidos.get(p.id, 0),
            "aprovados": desfechos.get((p.id, "aprovado"), 0),
            "contratados": desfechos.get((p.id, "contratado"), 0),
        })
    campos = ("cliques", "pessoas", "pedidos", "aprovados", "contratados")
    return {
        "dias": (ate - de).days + 1,
        "de": de.isoformat(),
        "ate": ate.isoformat(),
        "parceiros": saida,
        "totais": {c: sum(item[c] for item in saida) for c in campos},
        "texto_botao": TEXTO_BOTAO,
    }
