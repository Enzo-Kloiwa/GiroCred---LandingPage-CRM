"""Alertas por estado para o analista: crédito a idosos, aposentados e pensionistas.

Conferido em 09/12/2026 no repositório ctresb/leis (commit c9f21b4). A validade da lei
da Paraíba sobre assinatura física foi conferida no portal de notícias do STF (ADI 7027).

Isto NÃO é parecer jurídico. O jurídico revisa este arquivo antes do uso com clientes
reais e sempre que surgir lei estadual nova. Ausência de um estado aqui não quer dizer
que ele não tenha regra: a base consultada não tem leis estaduais do Paraná nem do
Rio de Janeiro, e a busca foi feita por palavras-chave.

O estado vem do DDD do celular. DDD não prova residência (a pessoa pode ter mudado de
estado sem trocar o número), por isso a ficha diz "o DDD indica".
"""
from __future__ import annotations

VERIFICADO_EM = "2026-12-09"

UF_NOME = {
    "AC": "Acre", "AL": "Alagoas", "AM": "Amazonas", "AP": "Amapá", "BA": "Bahia",
    "CE": "Ceará", "DF": "Distrito Federal", "ES": "Espírito Santo", "GO": "Goiás",
    "MA": "Maranhão", "MG": "Minas Gerais", "MS": "Mato Grosso do Sul", "MT": "Mato Grosso",
    "PA": "Pará", "PB": "Paraíba", "PE": "Pernambuco", "PI": "Piauí", "PR": "Paraná",
    "RJ": "Rio de Janeiro", "RN": "Rio Grande do Norte", "RO": "Rondônia", "RR": "Roraima",
    "RS": "Rio Grande do Sul", "SC": "Santa Catarina", "SE": "Sergipe", "SP": "São Paulo",
    "TO": "Tocantins",
}

_DDD_POR_UF = {
    "SP": (11, 12, 13, 14, 15, 16, 17, 18, 19), "RJ": (21, 22, 24), "ES": (27, 28),
    "MG": (31, 32, 33, 34, 35, 37, 38), "PR": (41, 42, 43, 44, 45, 46), "SC": (47, 48, 49),
    "RS": (51, 53, 54, 55), "DF": (61,), "GO": (62, 64), "TO": (63,), "MT": (65, 66),
    "MS": (67,), "AC": (68,), "RO": (69,), "BA": (71, 73, 74, 75, 77), "SE": (79,),
    "PE": (81, 87), "AL": (82,), "PB": (83,), "RN": (84,), "CE": (85, 88), "PI": (86, 89),
    "PA": (91, 93, 94), "AM": (92, 97), "RR": (95,), "AP": (96,), "MA": (98, 99),
}
DDD_UF = {ddd: uf for uf, ddds in _DDD_POR_UF.items() for ddd in ddds}

# Textos curtos e repetidos
_TEL_APOS = "Proíbe oferecer ou fechar empréstimo por telefone com aposentado ou pensionista."
_ASSINATURA = "Pessoa idosa: contrato de crédito feito pela internet ou por telefone exige assinatura física."
_ENCARGOS = "Contrato com aposentado ou pensionista deve discriminar todos os encargos, tributos e juros."
_CONSIG_PUBLI = ("Consignado: proíbe oferta por telefone ou mensagem e publicidade dirigida a idosos, "
                 "aposentados e pensionistas. Toda publicidade de crédito precisa alertar sobre o risco "
                 "de superendividamento.")

REGRAS: dict[str, list[tuple[str, str]]] = {
    "AC": [("Lei nº 3.898/2022", "Proíbe oferecer ou fechar por telefone crédito com desconto em benefício "
                                 "ou em conta para pessoa idosa, analfabeta ou com deficiência mental.")],
    "AM": [("Lei nº 5.908/2022", _TEL_APOS), ("Lei nº 7.128/2024", _ASSINATURA),
           ("Lei nº 6.087/2022", _ENCARGOS)],
    "AP": [("Lei nº 2.840/2023", _ASSINATURA)],
    "CE": [("Lei nº 18.627/2023", _TEL_APOS)],
    "DF": [("Lei nº 6.930/2021", "Proíbe oferecer ou fechar empréstimo ou cartão consignado por telefone "
                                 "com pessoa idosa, aposentada ou pensionista.")],
    "ES": [("Leis nº 11.000/2019 e nº 11.810/2023", _TEL_APOS)],
    "GO": [("Lei nº 22.036/2023", "Proíbe oferecer ou fechar empréstimo por telefone com pessoa idosa.")],
    "MG": [("Lei nº 24.507/2023", "Protege idosos, aposentados, pensionistas e outros consumidores vulneráveis "
                                  "contra publicidade, oferta e contratação abusivas de crédito.")],
    "MS": [("Lei nº 5.750/2021", _TEL_APOS)],
    "MT": [("Lei nº 11.692/2022", _TEL_APOS), ("Lei nº 12.060/2023", _ENCARGOS)],
    "PA": [("Lei nº 9.279/2021", _TEL_APOS), ("Lei nº 10.891/2025", _CONSIG_PUBLI)],
    "PB": [("Lei nº 11.353/2019", _TEL_APOS),
           ("Lei nº 12.027/2021", _ASSINATURA + " O STF confirmou a validade (ADI 7027).")],
    "PE": [("Lei nº 16.559/2019, art. 64-C, § 6º-A", "Proíbe telemarketing ativo, oferta, proposta ou publicidade "
                                                     "para convencer aposentado ou pensionista a contratar "
                                                     "empréstimo, salvo pedido expresso dele por telefone.")],
    "PI": [("Lei nº 7.957/2023", _TEL_APOS), ("Lei nº 8.281/2024", _ASSINATURA)],
    "PR": [("Lei nº 20.276/2020", "Proíbe telemarketing, oferta, proposta ou publicidade para convencer "
                                  "aposentado ou pensionista a contratar empréstimo. O STF confirmou a "
                                  "validade (ADI 6727).")],
    "RN": [("Lei nº 11.828/2024", "Pessoa idosa: contrato de crédito feito pela internet ou por telefone exige "
                                  "assinatura física ou procedimento de segurança.")],
    "RO": [("Lei nº 4.620/2019", _TEL_APOS), ("Lei nº 5.819/2024", _ASSINATURA)],
    "RR": [("Lei nº 1.708/2022", _TEL_APOS),
           ("Lei nº 1.895/2023", "Pessoa idosa: crédito consignado feito pela internet ou por telefone exige "
                                 "assinatura física.")],
    "RS": [("Lei nº 16.271/2025", "Proíbe fechar empréstimo de qualquer natureza por telefone com aposentado "
                                  "ou pensionista.")],
    "SE": [("Lei nº 9.283/2023", "Pessoa idosa: contrato de crédito exige assinatura física ou procedimento "
                                 "de segurança.")],
    "SP": [("Lei nº 17.832/2023, arts. 85 e 86", "Proíbe fechar por telefone empréstimo que o aposentado ou "
                                                 "pensionista não pediu expressamente.")],
    "TO": [("Lei nº 4.221/2023", _ASSINATURA), ("Lei nº 5.008/2026", _CONSIG_PUBLI)],
}


def uf_do_celular(celular: str | None) -> str | None:
    """UF provável pelo DDD de um celular guardado só com dígitos (ex.: 83987654321)."""
    if not celular or len(celular) < 2 or not celular[:2].isdigit():
        return None
    return DDD_UF.get(int(celular[:2]))


def alertas(uf: str | None) -> list[dict]:
    return [{"norma": norma, "regra": regra} for norma, regra in REGRAS.get(uf or "", [])]
