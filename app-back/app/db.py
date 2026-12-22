"""Conexão com o banco e modelos (SQLAlchemy 2).

Dados pessoais ficam cifrados nas colunas *_enc (ver cripto.py). O CPF também
tem um índice HMAC (cpf_indice) para achar pedidos repetidos sem guardar o CPF
em texto puro.
"""
from __future__ import annotations

import os
from datetime import date, datetime, timezone

from sqlalchemy import (Boolean, Date, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint,
                        create_engine, event, text)
from sqlalchemy.orm import (DeclarativeBase, Mapped, mapped_column,
                            relationship, sessionmaker)
from sqlalchemy.pool import NullPool
from sqlalchemy.types import TypeDecorator


def agora() -> datetime:
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    pass


class UTC(TypeDecorator):
    """Datas sempre em UTC e com fuso (o SQLite guarda sem fuso; aqui corrigimos na ida e na volta)."""

    impl = DateTime(timezone=True)
    cache_ok = True

    def process_bind_param(self, valor, dialect):
        if valor is None:
            return None
        if valor.tzinfo is None:
            valor = valor.replace(tzinfo=timezone.utc)
        valor = valor.astimezone(timezone.utc)
        return valor.replace(tzinfo=None) if dialect.name == "sqlite" else valor

    def process_result_value(self, valor, dialect):
        if valor is not None and valor.tzinfo is None:
            valor = valor.replace(tzinfo=timezone.utc)
        return valor


class Admin(Base):
    __tablename__ = "admins"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    usuario: Mapped[str] = mapped_column(String(40), unique=True, index=True)
    senha_hash: Mapped[str] = mapped_column(String(255))
    totp_enc: Mapped[str] = mapped_column(Text)
    papel: Mapped[str] = mapped_column(String(20), default="analista")
    ativo: Mapped[bool] = mapped_column(Boolean, default=True)
    criado_em: Mapped[datetime] = mapped_column(UTC(), default=agora)
    ultimo_login_em: Mapped[datetime | None] = mapped_column(UTC(), nullable=True)
    falhas: Mapped[int] = mapped_column(Integer, default=0)
    bloqueado_ate: Mapped[datetime | None] = mapped_column(UTC(), nullable=True)
    ultimo_totp_passo: Mapped[int] = mapped_column(Integer, default=0)


class Sessao(Base):
    __tablename__ = "sessoes"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)  # SHA-256 do token
    admin_id: Mapped[int] = mapped_column(ForeignKey("admins.id", ondelete="CASCADE"), index=True)
    csrf: Mapped[str] = mapped_column(String(64))
    criada_em: Mapped[datetime] = mapped_column(UTC(), default=agora)
    ultimo_uso_em: Mapped[datetime] = mapped_column(UTC(), default=agora)
    expira_em: Mapped[datetime] = mapped_column(UTC())
    ua_hash: Mapped[str] = mapped_column(String(64))
    ip_enc: Mapped[str | None] = mapped_column(Text, nullable=True)


class Lead(Base):
    __tablename__ = "leads"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    protocolo: Mapped[str] = mapped_column(String(16), unique=True, index=True)
    criado_em: Mapped[datetime] = mapped_column(UTC(), default=agora, index=True)
    status: Mapped[str] = mapped_column(String(20), index=True)
    status_desde: Mapped[datetime] = mapped_column(UTC(), default=agora)

    valor: Mapped[int] = mapped_column(Integer)
    parcelas: Mapped[int] = mapped_column(Integer)
    faixa_renda: Mapped[str] = mapped_column(String(20))
    ocupacao: Mapped[str] = mapped_column(String(20))

    nome_enc: Mapped[str | None] = mapped_column(Text, nullable=True)
    cpf_enc: Mapped[str | None] = mapped_column(Text, nullable=True)
    cpf_indice: Mapped[str | None] = mapped_column(String(64), index=True, nullable=True)
    nascimento_enc: Mapped[str | None] = mapped_column(Text, nullable=True)
    celular_enc: Mapped[str | None] = mapped_column(Text, nullable=True)
    email_enc: Mapped[str | None] = mapped_column(Text, nullable=True)

    marketing_optin: Mapped[bool] = mapped_column(Boolean, default=False)
    autorizacao_scr_em: Mapped[datetime | None] = mapped_column(UTC(), nullable=True)
    declaracao_titular_em: Mapped[datetime | None] = mapped_column(UTC(), nullable=True)
    versao_textos: Mapped[str] = mapped_column(String(40))
    origem_ip_enc: Mapped[str | None] = mapped_column(Text, nullable=True)
    origem_ua_enc: Mapped[str | None] = mapped_column(Text, nullable=True)

    motivo_negativa: Mapped[str | None] = mapped_column(String(40), nullable=True)
    scr_consultado_em: Mapped[datetime | None] = mapped_column(UTC(), nullable=True)
    retencao_ate: Mapped[datetime] = mapped_column(UTC(), index=True)
    anonimizado_em: Mapped[datetime | None] = mapped_column(UTC(), nullable=True, index=True)

    historico: Mapped[list["HistoricoStatus"]] = relationship(
        back_populates="lead", cascade="all, delete-orphan", order_by="HistoricoStatus.id")
    notas: Mapped[list["Nota"]] = relationship(
        back_populates="lead", cascade="all, delete-orphan", order_by="Nota.id")


class HistoricoStatus(Base):
    __tablename__ = "historico_status"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    lead_id: Mapped[str] = mapped_column(ForeignKey("leads.id", ondelete="CASCADE"), index=True)
    de: Mapped[str | None] = mapped_column(String(20), nullable=True)
    para: Mapped[str] = mapped_column(String(20))
    motivo: Mapped[str | None] = mapped_column(String(40), nullable=True)
    admin_id: Mapped[int | None] = mapped_column(ForeignKey("admins.id"), nullable=True)
    em: Mapped[datetime] = mapped_column(UTC(), default=agora)

    lead: Mapped[Lead] = relationship(back_populates="historico")


class Nota(Base):
    __tablename__ = "notas"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    lead_id: Mapped[str] = mapped_column(ForeignKey("leads.id", ondelete="CASCADE"), index=True)
    admin_id: Mapped[int] = mapped_column(ForeignKey("admins.id"))
    texto_enc: Mapped[str] = mapped_column(Text)
    em: Mapped[datetime] = mapped_column(UTC(), default=agora)

    lead: Mapped[Lead] = relationship(back_populates="notas")


class AutorizacaoSCR(Base):
    """Prova da autorização de consulta ao SCR, guardada 5 anos após a última consulta
    (Resolução CMN nº 5.037/2022, art. 12, § 3º), mesmo depois de anonimizar o pedido."""

    __tablename__ = "autorizacoes_scr"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    protocolo: Mapped[str] = mapped_column(String(16), index=True)
    nome_enc: Mapped[str | None] = mapped_column(Text, nullable=True)
    cpf_enc: Mapped[str | None] = mapped_column(Text, nullable=True)
    cpf_indice: Mapped[str | None] = mapped_column(String(64), index=True, nullable=True)
    autorizada_em: Mapped[datetime] = mapped_column(UTC())
    versao_textos: Mapped[str] = mapped_column(String(40))
    ip_enc: Mapped[str | None] = mapped_column(Text, nullable=True)
    ultima_consulta_em: Mapped[datetime] = mapped_column(UTC())
    guardar_ate: Mapped[datetime] = mapped_column(UTC(), index=True)


class Auditoria(Base):
    """Trilha de auditoria encadeada por hash: apagar ou alterar uma linha quebra a cadeia."""

    __tablename__ = "auditoria"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    em: Mapped[datetime] = mapped_column(UTC(), default=agora, index=True)
    admin_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    usuario: Mapped[str | None] = mapped_column(String(40), nullable=True)
    acao: Mapped[str] = mapped_column(String(40), index=True)
    protocolo: Mapped[str | None] = mapped_column(String(16), nullable=True)
    detalhe: Mapped[str | None] = mapped_column(String(300), nullable=True)
    ip_enc: Mapped[str | None] = mapped_column(Text, nullable=True)
    hash_anterior: Mapped[str] = mapped_column(String(64))
    hash: Mapped[str] = mapped_column(String(64))


class EventoLimite(Base):
    """Tentativas recentes (login, cotação) para limitar abuso quando há mais de uma instância.

    A chave é guardada como HMAC: o IP do visitante não fica em claro. Linhas com mais de um
    dia são apagadas pela rotina diária.
    """

    __tablename__ = "eventos_limite"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    chave: Mapped[str] = mapped_column(String(64), index=True)
    em: Mapped[datetime] = mapped_column(UTC(), default=agora, index=True)


class Convite(Base):
    """Convite para entrar na equipe do CRM (ou para refazer senha e 2 fatores de quem já está nela).

    O link leva um segredo que só existe nele: aqui fica o hash. Vale uma vez, até expira_em.
    Senha e chave de 2 fatores ficam pendentes até a pessoa confirmar o código, e são apagadas
    daqui quando o convite é usado, cancelado ou vence.
    """

    __tablename__ = "convites"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    tipo: Mapped[str] = mapped_column(String(12), default="novo")        # novo | redefinir
    usuario: Mapped[str] = mapped_column(String(40), index=True)
    papel: Mapped[str] = mapped_column(String(20), default="analista")
    email_enc: Mapped[str | None] = mapped_column(Text, nullable=True)
    admin_id: Mapped[int | None] = mapped_column(ForeignKey("admins.id"), nullable=True)  # quem vai entrar
    criado_por: Mapped[int | None] = mapped_column(ForeignKey("admins.id"), nullable=True)
    criado_em: Mapped[datetime] = mapped_column(UTC(), default=agora)
    expira_em: Mapped[datetime] = mapped_column(UTC(), index=True)
    usado_em: Mapped[datetime | None] = mapped_column(UTC(), nullable=True)
    revogado_em: Mapped[datetime | None] = mapped_column(UTC(), nullable=True)
    totp_pendente_enc: Mapped[str | None] = mapped_column(Text, nullable=True)
    falhas: Mapped[int] = mapped_column(Integer, default=0)


class SolicitacaoTitular(Base):
    """Pedido de quem é dono dos dados (LGPD, art. 18): cópia, parar ofertas ou outro pedido.

    Cópia e "parar ofertas" são atendidos sozinhos por um link enviado ao e-mail que já consta no
    pedido. O resto vira tarefa no CRM, com prazo de 15 dias.
    """

    __tablename__ = "solicitacoes_titular"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    protocolo: Mapped[str] = mapped_column(String(16), unique=True, index=True)
    tipo: Mapped[str] = mapped_column(String(20))
    estado: Mapped[str] = mapped_column(String(20), index=True)
    cpf_indice: Mapped[str | None] = mapped_column(String(64), index=True, nullable=True)
    email_enc: Mapped[str | None] = mapped_column(Text, nullable=True)
    detalhe_enc: Mapped[str | None] = mapped_column(Text, nullable=True)
    resposta_enc: Mapped[str | None] = mapped_column(Text, nullable=True)
    confere: Mapped[bool] = mapped_column(Boolean, default=False)       # CPF e e-mail batem com um pedido
    token_hash: Mapped[str | None] = mapped_column(String(64), unique=True, index=True, nullable=True)
    token_expira_em: Mapped[datetime | None] = mapped_column(UTC(), nullable=True)
    aberturas: Mapped[int] = mapped_column(Integer, default=0)
    criada_em: Mapped[datetime] = mapped_column(UTC(), default=agora, index=True)
    prazo_em: Mapped[datetime] = mapped_column(UTC())
    concluida_em: Mapped[datetime | None] = mapped_column(UTC(), nullable=True)
    concluida_por: Mapped[int | None] = mapped_column(ForeignKey("admins.id"), nullable=True)


class VisitaDia(Base):
    """Visitas ao site por dia (horário de Brasília). Só números: nenhum dado pessoal."""

    __tablename__ = "visitas_dia"

    dia: Mapped[date] = mapped_column(Date, primary_key=True)
    visitantes: Mapped[int] = mapped_column(Integer, default=0)
    visualizacoes: Mapped[int] = mapped_column(Integer, default=0)


class VisitanteDia(Base):
    """Marca anônima de quem já foi contado hoje (HMAC com um sal sorteado para o dia).

    O sal é apagado no dia seguinte e estas linhas também: depois disso nem nós conseguimos
    ligar a marca a um IP. Nada disso usa cookie.
    """

    __tablename__ = "visitantes_dia"
    __table_args__ = (UniqueConstraint("dia", "marca", name="uq_visitante_dia"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    dia: Mapped[date] = mapped_column(Date, index=True)
    marca: Mapped[str] = mapped_column(String(64))


class SalVisita(Base):
    __tablename__ = "sal_visita"

    dia: Mapped[date] = mapped_column(Date, primary_key=True)
    sal: Mapped[str] = mapped_column(String(64))


class Parceiro(Base):
    """Parceiro que indica clientes por um link (um botão no site dele).

    O código vai no link e fica visível na página do parceiro: não é senha nem chave de API.
    Ele só diz quem indicou o pedido e não dá acesso a nada.
    """

    __tablename__ = "parceiros"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    codigo: Mapped[str] = mapped_column(String(16), unique=True, index=True)
    nome: Mapped[str] = mapped_column(String(80))
    ativo: Mapped[bool] = mapped_column(Boolean, default=True)
    criado_em: Mapped[datetime] = mapped_column(UTC(), default=agora)
    criado_por: Mapped[int | None] = mapped_column(ForeignKey("admins.id"), nullable=True)
    desativado_em: Mapped[datetime | None] = mapped_column(UTC(), nullable=True)


class ContatoManual(Base):
    """Contato cadastrado à mão pela equipe: quem ligou, mandou mensagem ou foi atendido pessoalmente.

    Não é pedido de crédito: não tem valor, parcelas nem a autorização de consulta ao SCR, que só a
    própria pessoa dá no formulário do site. Quando ela manda o formulário (mesmo CPF), este cadastro
    é apagado e o pedido passa a valer (com uma nota automática na ficha). Um CPF por vez.
    """

    __tablename__ = "contatos_manuais"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    criado_em: Mapped[datetime] = mapped_column(UTC(), default=agora, index=True)
    criado_por: Mapped[int | None] = mapped_column(ForeignKey("admins.id"), nullable=True)
    origem: Mapped[str] = mapped_column(String(20))
    nome_enc: Mapped[str] = mapped_column(Text)
    cpf_enc: Mapped[str] = mapped_column(Text)
    cpf_indice: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    celular_enc: Mapped[str] = mapped_column(Text)
    email_enc: Mapped[str] = mapped_column(Text)
    # Quem cadastrou confirmou que a pessoa pediu ou aceitou o contato (registro da origem do dado).
    pedido_de_contato_em: Mapped[datetime] = mapped_column(UTC(), default=agora)
    contatado_em: Mapped[datetime | None] = mapped_column(UTC(), nullable=True)
    contatado_por: Mapped[int | None] = mapped_column(ForeignKey("admins.id"), nullable=True)
    retencao_ate: Mapped[datetime] = mapped_column(UTC(), index=True)


class LeadParceiro(Base):
    """Qual parceiro indicou o pedido. Fica mesmo depois de anonimizar o pedido (vira só número)."""

    __tablename__ = "leads_parceiros"

    lead_id: Mapped[str] = mapped_column(ForeignKey("leads.id", ondelete="CASCADE"), primary_key=True)
    parceiro_id: Mapped[int] = mapped_column(ForeignKey("parceiros.id"), index=True)
    em: Mapped[datetime] = mapped_column(UTC(), default=agora)


class CliqueParceiroDia(Base):
    """Cliques no link de cada parceiro por dia (horário de Brasília). Só números."""

    __tablename__ = "cliques_parceiro_dia"

    dia: Mapped[date] = mapped_column(Date, primary_key=True)
    parceiro_id: Mapped[int] = mapped_column(ForeignKey("parceiros.id"), primary_key=True)
    cliques: Mapped[int] = mapped_column(Integer, default=0)
    pessoas: Mapped[int] = mapped_column(Integer, default=0)


class MarcaParceiroDia(Base):
    """Marca anônima de quem já clicou hoje no link de um parceiro (mesmo sal diário das visitas).

    Apagada no dia seguinte, junto com o sal: depois disso a marca não liga mais a ninguém.
    """

    __tablename__ = "marcas_parceiro_dia"
    __table_args__ = (UniqueConstraint("dia", "parceiro_id", "marca", name="uq_marca_parceiro_dia"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    dia: Mapped[date] = mapped_column(Date, index=True)
    parceiro_id: Mapped[int] = mapped_column(Integer)
    marca: Mapped[str] = mapped_column(String(64))


class RegistroAcesso(Base):
    """Registros de acesso à aplicação (Marco Civil da Internet, art. 15: 6 meses)."""

    __tablename__ = "registros_acesso"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    em: Mapped[datetime] = mapped_column(UTC(), default=agora, index=True)
    ip_enc: Mapped[str | None] = mapped_column(Text, nullable=True)
    metodo: Mapped[str] = mapped_column(String(8))
    rota: Mapped[str] = mapped_column(String(120))
    status: Mapped[int] = mapped_column(Integer)


def criar_engine(url: str):
    argumentos = {"future": True, "pool_pre_ping": True}
    if url.startswith("sqlite"):
        argumentos["connect_args"] = {"check_same_thread": False}
    elif os.environ.get("VERCEL") == "1":
        # Cada instância da Vercel abre e fecha a conexão por pedido; quem mantém o "pool" é o
        # endereço com -pooler do Neon. Assim instâncias paradas não seguram conexões.
        argumentos["poolclass"] = NullPool
    engine = create_engine(url, **argumentos)
    if url.startswith("sqlite"):
        @event.listens_for(engine, "connect")
        def _pragmas(conexao, _registro):
            cursor = conexao.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.execute("PRAGMA journal_mode=WAL")
            cursor.execute("PRAGMA secure_delete=ON")  # apaga de verdade (sobrescreve com zeros)
            cursor.close()
    return engine


def criar_fabrica_sessoes(engine):
    return sessionmaker(bind=engine, expire_on_commit=False, future=True)


def criar_tabelas(engine) -> None:
    if engine.dialect.name == "postgresql":
        # Várias instâncias podem subir ao mesmo tempo: a trava evita duas criando a mesma tabela.
        with engine.begin() as conexao:
            conexao.execute(text("SELECT pg_advisory_xact_lock(7342001)"))
            Base.metadata.create_all(conexao)
    else:
        Base.metadata.create_all(engine)
