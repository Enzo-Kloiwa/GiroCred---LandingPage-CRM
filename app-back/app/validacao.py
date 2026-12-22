"""Validação no servidor. O navegador valida por conveniência; a regra que vale é esta."""
from __future__ import annotations

import re
from datetime import date

from pydantic import (BaseModel, ConfigDict, Field, StrictBool, StrictInt, ValidationInfo, field_validator,
                      model_validator)

from .config import (FAIXAS_RENDA, MOTIVOS_DESISTENCIA, MOTIVOS_NEGATIVA, OCUPACOES, ORIGENS_CONTATO, PAPEIS,
                     SEM_ORIGEM, STATUS)

_NOME = re.compile(r"^[A-Za-zÀ-ÖØ-öø-ÿ' .-]+$")
_EMAIL = re.compile(r"^[^\s@]{1,64}@[^\s@]{1,190}\.[^\s@]{2,24}$")
_CODIGO_PARCEIRO = re.compile(r"^[a-hjkmnp-z2-9]{8}$")       # igual a parceiros.PADRAO
_CONTROLE = re.compile(r"[\x00-\x1f\x7f<>]")


def cpf_valido(cpf: str) -> bool:
    if not re.fullmatch(r"\d{11}", cpf or "") or cpf == cpf[0] * 11:
        return False
    for tamanho in (9, 10):
        soma = sum(int(cpf[i]) * (tamanho + 1 - i) for i in range(tamanho))
        if (soma * 10) % 11 % 10 != int(cpf[tamanho]):
            return False
    return True


def idade_em(nascimento: date, hoje: date | None = None) -> int:
    hoje = hoje or date.today()
    anos = hoje.year - nascimento.year
    if (hoje.month, hoje.day) < (nascimento.month, nascimento.day):
        anos -= 1
    return anos


def validar_nome(v: str) -> str:
    v = re.sub(r"\s+", " ", v.strip())
    if len(v) < 5 or len(v) > 120 or len(v.split(" ")) < 2 or not _NOME.fullmatch(v):
        raise ValueError("nome completo, só com letras")
    return v


def validar_celular(v: str) -> str:
    v = re.sub(r"\D+", "", v)
    if not re.fullmatch(r"[1-9][1-9]9\d{8}", v):
        raise ValueError("celular com DDD, 11 números")
    return v


def validar_email(v: str) -> str:
    v = v.strip().lower()
    if len(v) > 160 or not _EMAIL.fullmatch(v):
        raise ValueError("e-mail inválido")
    return v


class Cotacao(BaseModel):
    """Corpo de POST /api/cotacao. Campos extras são recusados."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    valor: StrictInt = Field(ge=1, le=10_000_000)
    parcelas: StrictInt = Field(ge=1, le=360)
    nome: str = Field(min_length=5, max_length=120)
    cpf: str = Field(min_length=11, max_length=11)
    data_nascimento: date
    celular: str = Field(min_length=11, max_length=11)
    email: str = Field(min_length=6, max_length=160)
    faixa_renda: str
    ocupacao: str
    autorizacao_scr: StrictBool
    declaracao_titular: StrictBool
    marketing_optin: StrictBool = False
    versao_textos: str = Field(min_length=1, max_length=40, pattern=r"^[a-z0-9-]+$")
    # Código do link do parceiro (/p/<código>). Um código fora do formato não recusa a cotação
    # de quem está pedindo crédito: só não marca indicação.
    parceiro: str | None = Field(default=None, max_length=64)

    @field_validator("parceiro")
    @classmethod
    def _parceiro(cls, v: str | None) -> str | None:
        return v if v and _CODIGO_PARCEIRO.fullmatch(v) else None

    @field_validator("nome")
    @classmethod
    def _nome(cls, v: str) -> str:
        return validar_nome(v)

    @field_validator("cpf")
    @classmethod
    def _cpf(cls, v: str) -> str:
        if not cpf_valido(v):
            raise ValueError("CPF inválido")
        return v

    @field_validator("data_nascimento")
    @classmethod
    def _nascimento(cls, v: date) -> date:
        anos = idade_em(v)
        if anos < 18:
            raise ValueError("é preciso ter 18 anos ou mais")
        if anos > 110:
            raise ValueError("data de nascimento improvável")
        return v

    @field_validator("celular")
    @classmethod
    def _celular(cls, v: str) -> str:
        if not re.fullmatch(r"\d{11}", v):
            raise ValueError("celular com DDD, 11 números")
        return validar_celular(v)

    @field_validator("email")
    @classmethod
    def _email(cls, v: str) -> str:
        return validar_email(v)

    @field_validator("faixa_renda")
    @classmethod
    def _faixa(cls, v: str) -> str:
        if v not in FAIXAS_RENDA:
            raise ValueError("faixa de renda inválida")
        return v

    @field_validator("ocupacao")
    @classmethod
    def _ocupacao(cls, v: str) -> str:
        if v not in OCUPACOES:
            raise ValueError("ocupação inválida")
        return v

    @field_validator("autorizacao_scr", "declaracao_titular")
    @classmethod
    def _obrigatorias(cls, v: bool) -> bool:
        if v is not True:
            raise ValueError("autorização obrigatória")
        return v


class NovoContato(BaseModel):
    """Corpo de POST {ADMIN}/api/contatos: contato cadastrado à mão pela equipe.

    Nome, CPF, celular e e-mail são obrigatórios. CPF e celular aceitam pontos, traços e parênteses.
    """

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    nome: str = Field(min_length=5, max_length=120)
    cpf: str = Field(min_length=11, max_length=14)
    celular: str = Field(min_length=10, max_length=20)
    email: str = Field(min_length=6, max_length=160)
    origem: str = SEM_ORIGEM
    pediu_contato: StrictBool

    @field_validator("nome")
    @classmethod
    def _nome(cls, v: str) -> str:
        return validar_nome(v)

    @field_validator("cpf")
    @classmethod
    def _cpf(cls, v: str) -> str:
        v = re.sub(r"[.\-\s]", "", v)
        if not cpf_valido(v):
            raise ValueError("CPF inválido")
        return v

    @field_validator("celular")
    @classmethod
    def _celular(cls, v: str) -> str:
        if not re.fullmatch(r"[\d\s().+-]+", v):
            raise ValueError("celular com DDD, 11 números")
        v = re.sub(r"\D+", "", v)
        if len(v) == 13 and v.startswith("55"):          # +55 colado na frente
            v = v[2:]
        return validar_celular(v)

    @field_validator("email")
    @classmethod
    def _email(cls, v: str) -> str:
        return validar_email(v)

    @field_validator("origem")
    @classmethod
    def _origem(cls, v: str) -> str:
        if v != SEM_ORIGEM and v not in ORIGENS_CONTATO:
            raise ValueError("origem inválida")
        return v

    @field_validator("pediu_contato")
    @classmethod
    def _pediu(cls, v: bool) -> bool:
        if v is not True:
            raise ValueError("confirme que a pessoa pediu ou aceitou o contato")
        return v


class MarcarContato(BaseModel):
    model_config = ConfigDict(extra="forbid")
    contatado: StrictBool


class Login(BaseModel):
    model_config = ConfigDict(extra="forbid")

    usuario: str = Field(min_length=3, max_length=40, pattern=r"^[a-z0-9._-]+$")
    senha: str = Field(min_length=1, max_length=128)
    codigo: str = Field(min_length=6, max_length=6, pattern=r"^\d{6}$")


class MudancaStatus(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    status: str
    motivo: str | None = None
    observacao: str | None = Field(default=None, max_length=1000)

    @field_validator("status")
    @classmethod
    def _status(cls, v: str) -> str:
        if v not in STATUS:
            raise ValueError("status inválido")
        return v

    @field_validator("motivo")
    @classmethod
    def _motivo(cls, v: str | None) -> str | None:
        if v is not None and v not in MOTIVOS_NEGATIVA and v not in MOTIVOS_DESISTENCIA:
            raise ValueError("motivo inválido")
        return v


class NovaNota(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    texto: str = Field(min_length=1, max_length=1000)


class ConfirmacaoExclusao(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    confirmacao: str = Field(min_length=1, max_length=16)


CAMPOS_CORRIGIVEIS = {"nome": validar_nome, "celular": validar_celular, "email": validar_email}


class Correcao(BaseModel):
    """Correção de dado a pedido do titular (CDC, art. 43, § 3º; LGPD, art. 18, III)."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    campo: str
    valor: str = Field(min_length=1, max_length=160)

    @field_validator("campo")
    @classmethod
    def _campo(cls, v: str) -> str:
        if v not in CAMPOS_CORRIGIVEIS:
            raise ValueError("campo não pode ser corrigido por aqui")
        return v

    @model_validator(mode="after")
    def _valor(self):
        self.valor = CAMPOS_CORRIGIVEIS[self.campo](self.valor)
        return self


# ------------------------------------------------------------------ equipe

_TOKEN = r"^[A-Za-z0-9_-]{20,100}$"


class NovoConvite(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    usuario: str = Field(min_length=3, max_length=40)
    papel: str
    validade_horas: StrictInt
    email: str | None = Field(default=None, max_length=160)

    @field_validator("papel")
    @classmethod
    def _papel(cls, v: str) -> str:
        if v not in PAPEIS:
            raise ValueError("papel inválido")
        return v

    @field_validator("email")
    @classmethod
    def _email(cls, v: str | None) -> str | None:
        return validar_email(v) if v else None


class Redefinicao(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    validade_horas: StrictInt
    email: str | None = Field(default=None, max_length=160)

    @field_validator("email")
    @classmethod
    def _email(cls, v: str | None) -> str | None:
        return validar_email(v) if v else None


class AberturaConvite(BaseModel):
    model_config = ConfigDict(extra="forbid")

    token: str = Field(pattern=_TOKEN)


class AceiteConvite(BaseModel):
    model_config = ConfigDict(extra="forbid")

    token: str = Field(pattern=_TOKEN)
    senha: str = Field(min_length=1, max_length=128)
    codigo: str = Field(pattern=r"^\d{6}$")


# ---------------------------------------------------------------- titulares

TIPOS_TITULAR = ("copia", "parar_ofertas", "outro")


class PedidoTitular(BaseModel):
    """Corpo de POST /api/meus-dados."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    cpf: str = Field(min_length=11, max_length=11)
    email: str = Field(min_length=6, max_length=160)
    tipo: str
    detalhe: str | None = Field(default=None, max_length=1000, validate_default=True)

    @field_validator("cpf")
    @classmethod
    def _cpf(cls, v: str) -> str:
        if not cpf_valido(v):
            raise ValueError("CPF inválido")
        return v

    @field_validator("email")
    @classmethod
    def _email(cls, v: str) -> str:
        return validar_email(v)

    @field_validator("tipo")
    @classmethod
    def _tipo(cls, v: str) -> str:
        if v not in TIPOS_TITULAR:
            raise ValueError("tipo inválido")
        return v

    @field_validator("detalhe")
    @classmethod
    def _detalhe(cls, v: str | None, info: ValidationInfo) -> str | None:
        tipo = info.data.get("tipo")
        if tipo == "outro" and not v:
            raise ValueError("descreva o pedido")
        return v if tipo == "outro" else None


class LinkTitular(BaseModel):
    model_config = ConfigDict(extra="forbid")

    token: str = Field(pattern=_TOKEN)


class ConclusaoTitular(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    resposta: str = Field(min_length=3, max_length=1000)


class NovoParceiro(BaseModel):
    """Cadastro de parceiro no CRM: só o nome (empresa ou pessoa que vai colocar o botão)."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    nome: str = Field(min_length=2, max_length=80)

    @field_validator("nome")
    @classmethod
    def _nome(cls, v: str) -> str:
        v = re.sub(r"\s+", " ", v)
        if _CONTROLE.search(v) or len(v) < 2:
            raise ValueError("nome inválido")
        return v
