"""Números do CRM: visitas ao site, indicadores e relatórios.

Nada aqui devolve nome, CPF ou contato. Os relatórios listam pedidos só por protocolo e
números (valor, prazo, faixa de renda, ocupação, etapa).

Datas são agrupadas pelo dia no horário de Brasília. Contagens de desfecho (aprovado, negado,
desistiu, contratado) seguem a data em que o pedido entrou naquela etapa; um pedido conta uma
vez por etapa no período, mesmo que tenha ido e voltado.
"""
from __future__ import annotations

import hashlib
import hmac
import re
import secrets
import statistics
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta

from sqlalchemy import func, select

from .config import (FAIXAS_RENDA, FUSO_BRASILIA, MOTIVOS_DESISTENCIA, MOTIVOS_NEGATIVA, OCUPACOES, STATUS)
from .db import (HistoricoStatus, Lead, LeadParceiro, MarcaParceiroDia, Parceiro, SalVisita, VisitaDia, VisitanteDia,
                 agora)

DESFECHOS = {"aprovado": "aprovados", "negado": "negados", "desistiu": "desistencias", "contratado": "contratados"}
# Filtros de data do CRM: a data inicial vai até 2 anos para trás e um período tem até 2 anos.
MAX_DIAS_ATRAS = 730
MAX_DIAS_PERIODO = 731
MAX_DIAS_RELATORIO = MAX_DIAS_PERIODO
ATALHOS_DIAS = (7, 30, 90, 365)

# Faixas só para agrupar os gráficos (não são regras de crédito).
FAIXAS_VALOR = (
    ("ate-1000", "Até R$ 1.000", 1_000),
    ("1001-3000", "De R$ 1.001 a R$ 3.000", 3_000),
    ("3001-5000", "De R$ 3.001 a R$ 5.000", 5_000),
    ("5001-10000", "De R$ 5.001 a R$ 10.000", 10_000),
    ("10001-50000", "De R$ 10.001 a R$ 50.000", 50_000),
    ("acima-50000", "Acima de R$ 50.000", None),
)
FAIXAS_PARCELAS = (
    ("ate-6", "Até 6 parcelas", 6),
    ("7-12", "De 7 a 12 parcelas", 12),
    ("13-24", "De 13 a 24 parcelas", 24),
    ("25-48", "De 25 a 48 parcelas", 48),
    ("acima-48", "Mais de 48 parcelas", None),
)
# Funil do período: dos pedidos que chegaram, quantos passaram por cada etapa (em qualquer momento).
ETAPAS_FUNIL = (
    ("pedidos", "Pedidos recebidos", None),
    ("analisados", "Chegaram à análise", frozenset({"em_analise", "aprovado", "contratado", "negado"})),
    ("aprovados", "Aprovados", frozenset({"aprovado", "contratado"})),
    ("contratados", "Contratados", frozenset({"contratado"})),
)
DIAS_SEMANA = ("Segunda", "Terça", "Quarta", "Quinta", "Sexta", "Sábado", "Domingo")


class PeriodoInvalido(ValueError):
    """Período recusado. A mensagem já é a que aparece na tela."""


def validar_periodo(de: date, ate: date) -> None:
    hoje = hoje_local()
    if de > ate:
        raise PeriodoInvalido("A data inicial precisa vir antes da final.")
    if ate > hoje + timedelta(days=1):                 # 1 dia de folga para o fuso de quem usa
        raise PeriodoInvalido("A data final não pode ser depois de hoje.")
    if de < hoje - timedelta(days=MAX_DIAS_ATRAS):
        raise PeriodoInvalido("Escolha datas dos últimos 2 anos.")
    if (ate - de).days + 1 > MAX_DIAS_PERIODO:
        raise PeriodoInvalido("Escolha um período de até 2 anos.")


def periodo_da_consulta(params, padrao_dias: int = 30, atalhos=ATALHOS_DIAS, exigir_datas: bool = False) -> tuple[date, date]:
    """Lê ?de=AAAA-MM-DD&ate=AAAA-MM-DD (datas livres) ou ?dias=N (atalho). Levanta PeriodoInvalido."""
    de_txt, ate_txt = params.get("de"), params.get("ate")
    if exigir_datas or de_txt is not None or ate_txt is not None:
        try:
            de, ate = date.fromisoformat(de_txt or ""), date.fromisoformat(ate_txt or "")
        except ValueError:
            raise PeriodoInvalido("Escolha as duas datas do período.") from None
        validar_periodo(de, ate)
        return de, ate
    bruto = params.get("dias", str(padrao_dias))
    if bruto not in {str(d) for d in atalhos}:
        raise PeriodoInvalido("Período inválido.")
    hoje = hoje_local()
    return hoje - timedelta(days=int(bruto) - 1), hoje

# Robôs, pré-visualizações de links e ferramentas: não contam como visita.
_ROBOS = re.compile(
    r"bot|crawl|spider|slurp|preview|facebookexternalhit|whatsapp|telegram|discord|slack|skype|"
    r"headless|lighthouse|pagespeed|pingdom|uptime|monitor|curl|wget|python|httpx|aiohttp|java/|"
    r"go-http|okhttp|axios|node-fetch|undici|scrapy|semrush|ahrefs|mj12|petal|yandex|bytespider|"
    r"gptbot|ccbot|claude|anthropic|perplexity|vercel", re.I)


def dia_local(momento: datetime) -> date:
    return momento.astimezone(FUSO_BRASILIA).date()


def meia_noite(d: date) -> datetime:
    """Meia-noite do dia d em Brasília, como data com fuso (compara direto com as colunas UTC)."""
    return datetime(d.year, d.month, d.day, tzinfo=FUSO_BRASILIA)


def hoje_local() -> date:
    return dia_local(agora())


# --------------------------------------------------------------------- visitas

def e_visita_de_pessoa(metodo: str, ua: str | None, cabecalhos) -> bool:
    if metodo != "GET" or not ua or len(ua) < 20 or _ROBOS.search(ua):
        return False
    proposito = (cabecalhos.get("sec-purpose") or cabecalhos.get("purpose") or "").lower()
    if "prefetch" in proposito or "prerender" in proposito:
        return False
    modo = cabecalhos.get("sec-fetch-mode")
    return not modo or modo == "navigate"


def _insert(db):
    if db.get_bind().dialect.name == "postgresql":
        from sqlalchemy.dialects.postgresql import insert
    else:
        from sqlalchemy.dialects.sqlite import insert
    return insert


def registrar_visita(db, ip: str, ua: str, momento: datetime | None = None) -> None:
    """Conta uma visualização e, se for a primeira do dia para este visitante, um visitante.

    O visitante vira uma marca HMAC(sal do dia, IP + navegador). O sal é sorteado por dia e
    apagado depois, então a marca não pode ser ligada de volta ao IP. Sem cookie.
    """
    insert = _insert(db)
    dia = dia_local(momento or agora())
    db.execute(insert(SalVisita).values(dia=dia, sal=secrets.token_hex(32))
               .on_conflict_do_nothing(index_elements=["dia"]))
    sal = db.scalar(select(SalVisita.sal).where(SalVisita.dia == dia))
    marca = hmac.new(sal.encode(), f"{ip}|{ua}".encode(), hashlib.sha256).hexdigest()
    # RETURNING diz se a linha entrou (o rowcount não é confiável aqui em todos os drivers).
    novo = db.execute(insert(VisitanteDia).values(dia=dia, marca=marca)
                      .on_conflict_do_nothing(index_elements=["dia", "marca"])
                      .returning(VisitanteDia.id)).first() is not None
    soma = insert(VisitaDia).values(dia=dia, visitantes=1 if novo else 0, visualizacoes=1)
    db.execute(soma.on_conflict_do_update(index_elements=["dia"], set_={
        "visitantes": VisitaDia.visitantes + soma.excluded.visitantes,
        "visualizacoes": VisitaDia.visualizacoes + 1,
    }))
    db.commit()


# ------------------------------------------------------------------ séries

def _zeros() -> dict:
    return {"visitantes": 0, "visualizacoes": 0, "pedidos": 0, "valor_total": 0,
            "aprovados": 0, "negados": 0, "desistencias": 0, "contratados": 0, "valor_contratado": 0}


def _media(total: int, n: int) -> int | None:
    return round(total / n) if n else None


def numeros(db, de: date, ate: date) -> dict:
    """Série diária e totais do período [de, ate], dias inclusive."""
    inicio, fim = meia_noite(de), meia_noite(ate + timedelta(days=1))
    dias = [de + timedelta(days=i) for i in range((ate - de).days + 1)]
    por_dia = {d: _zeros() for d in dias}

    for criado, valor in db.execute(select(Lead.criado_em, Lead.valor)
                                    .where(Lead.criado_em >= inicio, Lead.criado_em < fim)):
        linha = por_dia.get(dia_local(criado))
        if linha is not None:
            linha["pedidos"] += 1
            linha["valor_total"] += valor

    vistos_dia, vistos_periodo = set(), set()
    totais_desfecho = {v: 0 for v in DESFECHOS.values()}
    valor_contratado = 0
    eventos = db.execute(select(HistoricoStatus.lead_id, HistoricoStatus.para, HistoricoStatus.em, Lead.valor)
                         .join(Lead, Lead.id == HistoricoStatus.lead_id)
                         .where(HistoricoStatus.em >= inicio, HistoricoStatus.em < fim,
                                HistoricoStatus.para.in_(tuple(DESFECHOS))))
    for lead_id, para, em, valor in eventos:
        d = dia_local(em)
        if (lead_id, para, d) not in vistos_dia and d in por_dia:
            vistos_dia.add((lead_id, para, d))
            por_dia[d][DESFECHOS[para]] += 1
            if para == "contratado":
                por_dia[d]["valor_contratado"] += valor
        if (lead_id, para) not in vistos_periodo:
            vistos_periodo.add((lead_id, para))
            totais_desfecho[DESFECHOS[para]] += 1
            if para == "contratado":
                valor_contratado += valor

    for dia, visitantes, visualizacoes in db.execute(
            select(VisitaDia.dia, VisitaDia.visitantes, VisitaDia.visualizacoes)
            .where(VisitaDia.dia >= de, VisitaDia.dia <= ate)):
        if dia in por_dia:
            por_dia[dia]["visitantes"] = visitantes
            por_dia[dia]["visualizacoes"] = visualizacoes

    serie = []
    for d in dias:
        linha = por_dia[d]
        serie.append({"dia": d.isoformat(), **linha, "valor_medio": _media(linha["valor_total"], linha["pedidos"])})

    pedidos = sum(l["pedidos"] for l in serie)
    valor_total = sum(l["valor_total"] for l in serie)
    visitantes = sum(l["visitantes"] for l in serie)
    totais = {
        "pedidos": pedidos,
        "valor_total": valor_total,
        "valor_medio": _media(valor_total, pedidos),
        "visitantes": visitantes,
        "visualizacoes": sum(l["visualizacoes"] for l in serie),
        # Pedidos a cada 100 visitantes (taxa de conversão do site), com 1 casa decimal.
        "conversao": round(100 * pedidos / visitantes, 1) if visitantes else None,
        **totais_desfecho,
        # Soma do valor PEDIDO por quem contratou no período (o contrato final pode ter outro valor).
        "valor_contratado": valor_contratado,
    }
    return {"de": de.isoformat(), "ate": ate.isoformat(), "serie": serie, "totais": totais}


def funil_atual(db) -> dict:
    contagem = dict(db.execute(select(Lead.status, func.count(Lead.id))
                               .where(Lead.anonimizado_em.is_(None)).group_by(Lead.status)).all())
    return {s: contagem.get(s, 0) for s in STATUS}


def _faixa(valor: int, faixas) -> str:
    for codigo, _rotulo, limite in faixas:
        if limite is None or valor <= limite:
            return codigo
    return faixas[-1][0]


def _em_ordem(valores, rotulos: dict) -> list[dict]:
    """Contagem na ordem fixa das categorias (as com zero também aparecem)."""
    contagem = Counter(valores)
    saida = [{"codigo": k, "rotulo": r, "quantidade": contagem.pop(k, 0)} for k, r in rotulos.items()]
    saida += [{"codigo": k, "rotulo": k, "quantidade": n} for k, n in sorted(contagem.items())]
    return saida


def _mediana_horas(inicios: dict, fins: dict) -> dict:
    horas = [(fins[i] - inicios[i]).total_seconds() / 3600 for i in fins if i in inicios]
    horas = [h for h in horas if h >= 0]
    return {"horas": round(statistics.median(horas), 1) if horas else None, "pedidos": len(horas)}


def coorte(db, de: date, ate: date) -> dict:
    """O que aconteceu com os pedidos que CHEGARAM no período: funil, situação hoje, perfil e tempos.

    Conta também pedidos com dados pessoais já excluídos (sobram só números, sem nome nem CPF).
    """
    inicio, fim = meia_noite(de), meia_noite(ate + timedelta(days=1))
    leads = db.execute(select(Lead.id, Lead.criado_em, Lead.valor, Lead.parcelas, Lead.faixa_renda,
                              Lead.ocupacao, Lead.status)
                       .where(Lead.criado_em >= inicio, Lead.criado_em < fim)).all()

    alcancadas = defaultdict(set)              # etapas por onde cada pedido já passou
    primeira = defaultdict(dict)               # primeira vez em cada etapa
    andamento = {}                             # primeira saída de "Esperando"
    for lead_id, de_status, para, em in db.execute(
            select(HistoricoStatus.lead_id, HistoricoStatus.de, HistoricoStatus.para, HistoricoStatus.em)
            .join(Lead, Lead.id == HistoricoStatus.lead_id)
            .where(Lead.criado_em >= inicio, Lead.criado_em < fim)):
        alcancadas[lead_id].add(para)
        if para not in primeira[lead_id] or em < primeira[lead_id][para]:
            primeira[lead_id][para] = em
        if de_status == "esperando" and (lead_id not in andamento or em < andamento[lead_id]):
            andamento[lead_id] = em
    for l in leads:
        alcancadas[l.id].add(l.status)

    funil = [{"etapa": chave, "rotulo": rotulo,
              "quantidade": len(leads) if etapas is None else sum(1 for l in leads if alcancadas[l.id] & etapas)}
             for chave, rotulo, etapas in ETAPAS_FUNIL]

    indicados = dict(db.execute(
        select(LeadParceiro.lead_id, Parceiro.nome)
        .join(Parceiro, Parceiro.id == LeadParceiro.parceiro_id)
        .join(Lead, Lead.id == LeadParceiro.lead_id)
        .where(Lead.criado_em >= inicio, Lead.criado_em < fim)).all())
    origens = Counter(indicados.get(l.id) for l in leads)
    por_origem = [{"codigo": "site", "rotulo": "Direto pelo site", "quantidade": origens.pop(None, 0)}]
    por_origem += [{"codigo": "parceiro", "rotulo": nome, "quantidade": n}
                   for nome, n in sorted(origens.items(), key=lambda item: (-item[1], item[0]))]

    horarios = [[0] * 24 for _ in DIAS_SEMANA]
    for l in leads:
        local = l.criado_em.astimezone(FUSO_BRASILIA)
        horarios[local.weekday()][local.hour] += 1

    criados = {l.id: l.criado_em for l in leads}
    decisao = {}
    for lead_id, etapas in primeira.items():
        momentos = [etapas[s] for s in ("aprovado", "negado") if s in etapas]
        if momentos:
            decisao[lead_id] = min(momentos)
    contrato = {lead_id: etapas["contratado"] for lead_id, etapas in primeira.items() if "contratado" in etapas}

    return {
        "funil": funil,
        "situacao": _em_ordem([l.status for l in leads], STATUS),
        "por_faixa_renda": _em_ordem([l.faixa_renda for l in leads], FAIXAS_RENDA),
        "por_ocupacao": _em_ordem([l.ocupacao for l in leads], OCUPACOES),
        "por_valor": _em_ordem([_faixa(l.valor, FAIXAS_VALOR) for l in leads], {c: r for c, r, _ in FAIXAS_VALOR}),
        "por_parcelas": _em_ordem([_faixa(l.parcelas, FAIXAS_PARCELAS) for l in leads],
                                  {c: r for c, r, _ in FAIXAS_PARCELAS}),
        "por_origem": por_origem,
        "horarios": {"dias": list(DIAS_SEMANA), "contagem": horarios},
        "tempos": {
            "primeiro_andamento": _mediana_horas(criados, andamento),
            "decisao": _mediana_horas(criados, decisao),
            "contrato": _mediana_horas(criados, contrato),
        },
    }


def motivos_do_periodo(db, de: date, ate: date) -> dict:
    """Motivos das negativas e desistências registradas no período (o último de cada pedido)."""
    inicio, fim = meia_noite(de), meia_noite(ate + timedelta(days=1))
    ultimos = {}
    for lead_id, para, motivo in db.execute(
            select(HistoricoStatus.lead_id, HistoricoStatus.para, HistoricoStatus.motivo)
            .where(HistoricoStatus.em >= inicio, HistoricoStatus.em < fim,
                   HistoricoStatus.para.in_(("negado", "desistiu")))
            .order_by(HistoricoStatus.em, HistoricoStatus.id)):
        ultimos[(lead_id, para)] = motivo or "sem_motivo"
    sem = {"sem_motivo": "Sem motivo registrado"}
    return {
        "motivos_negativa": _contar([m for (_l, p), m in ultimos.items() if p == "negado"],
                                    {**MOTIVOS_NEGATIVA, **sem}),
        "motivos_desistencia": _contar([m for (_l, p), m in ultimos.items() if p == "desistiu"],
                                       {**MOTIVOS_DESISTENCIA, **sem}),
    }


def indicadores(db, de: date, ate: date) -> dict:
    """Tudo o que a aba Indicadores mostra para o período [de, ate], comparado com o período anterior
    de mesmo tamanho (os N dias logo antes)."""
    n = (ate - de).days + 1
    atual = numeros(db, de, ate)
    ant_de, ant_ate = de - timedelta(days=n), de - timedelta(days=1)
    anterior = numeros(db, ant_de, ant_ate)
    return {
        **atual,
        "dias": n,
        "anterior": anterior["totais"],
        "anterior_de": ant_de.isoformat(),
        "anterior_ate": ant_ate.isoformat(),
        "serie_anterior": anterior["serie"],
        "agora": funil_atual(db),
        **coorte(db, de, ate),
        **motivos_do_periodo(db, de, ate),
        "gerado_em": agora().isoformat(),
    }


# ---------------------------------------------------------------- relatório

def _contar(valores, rotulos: dict) -> list[dict]:
    contagem = {}
    for v in valores:
        contagem[v] = contagem.get(v, 0) + 1
    return [{"codigo": k, "rotulo": rotulos.get(k, k), "quantidade": n}
            for k, n in sorted(contagem.items(), key=lambda item: (-item[1], item[0]))]


def relatorio(db, de: date, ate: date) -> dict:
    base = numeros(db, de, ate)
    inicio, fim = meia_noite(de), meia_noite(ate + timedelta(days=1))

    leads = db.scalars(select(Lead).where(Lead.criado_em >= inicio, Lead.criado_em < fim)
                       .order_by(Lead.criado_em)).all()
    indicacoes = dict(db.execute(
        select(LeadParceiro.lead_id, Parceiro.nome)
        .join(Parceiro, Parceiro.id == LeadParceiro.parceiro_id)
        .join(Lead, Lead.id == LeadParceiro.lead_id)
        .where(Lead.criado_em >= inicio, Lead.criado_em < fim)).all())
    pedidos = [{
        "protocolo": l.protocolo,
        "criado_em": l.criado_em.isoformat(),
        "valor": l.valor,
        "parcelas": l.parcelas,
        "faixa_renda": l.faixa_renda,
        "ocupacao": l.ocupacao,
        "status": l.status,
        "motivo": l.motivo_negativa,
        "dados_excluidos": l.anonimizado_em is not None,
        "parceiro": indicacoes.get(l.id),
    } for l in leads]

    # Pedidos por origem: cada parceiro e quem veio direto ao site. Contratados = etapa atual.
    origens = {}
    for l in leads:
        nome = indicacoes.get(l.id)
        linha = origens.setdefault(nome, {"parceiro": nome, "pedidos": 0, "contratados": 0})
        linha["pedidos"] += 1
        linha["contratados"] += 1 if l.status == "contratado" else 0
    por_parceiro = sorted(origens.values(), key=lambda o: (o["parceiro"] is None, -o["pedidos"], o["parceiro"] or ""))

    # Tempo até o primeiro andamento (sair de "Esperando"), para pedidos do período.
    primeiros = {}
    for lead_id, em in db.execute(select(HistoricoStatus.lead_id, func.min(HistoricoStatus.em))
                                  .where(HistoricoStatus.de == "esperando",
                                         HistoricoStatus.lead_id.in_([l.id for l in leads] or [""]))
                                  .group_by(HistoricoStatus.lead_id)):
        primeiros[lead_id] = em
    horas = [(primeiros[l.id] - l.criado_em).total_seconds() / 3600 for l in leads if l.id in primeiros]

    motivos = db.execute(select(HistoricoStatus.para, HistoricoStatus.motivo)
                         .where(HistoricoStatus.em >= inicio, HistoricoStatus.em < fim,
                                HistoricoStatus.para.in_(("negado", "desistiu")),
                                HistoricoStatus.motivo.is_not(None))).all()
    return {
        **base,
        "pedidos": pedidos,
        "primeira_resposta_horas": round(sum(horas) / len(horas), 1) if horas else None,
        "respondidos": len(horas),
        "motivos_negativa": _contar([m for p, m in motivos if p == "negado"], MOTIVOS_NEGATIVA),
        "motivos_desistencia": _contar([m for p, m in motivos if p == "desistiu"], MOTIVOS_DESISTENCIA),
        "por_faixa_renda": _contar([l.faixa_renda for l in leads], FAIXAS_RENDA),
        "por_ocupacao": _contar([l.ocupacao for l in leads], OCUPACOES),
        "por_parceiro": por_parceiro,
    }


def apagar_marcas_antigas(db, momento: datetime | None = None) -> int:
    """Rotina diária: some com o sal e as marcas de dias passados (só os totais ficam)."""
    from sqlalchemy import delete
    hoje = dia_local(momento or agora())
    db.execute(delete(SalVisita).where(SalVisita.dia < hoje))
    db.execute(delete(MarcaParceiroDia).where(MarcaParceiroDia.dia < hoje))
    return db.execute(delete(VisitanteDia).where(VisitanteDia.dia < hoje)).rowcount
