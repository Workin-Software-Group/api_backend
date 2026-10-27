"""Normaliza estado e cidade e filtra pelo endereço principal do cadastro."""

import unicodedata

from sqlalchemy import case, func, select

from app.models.models import Endereco

_ACENTOS = "ÁÀÂÃÄÅÉÈÊËÍÌÎÏÓÒÔÕÖÚÙÛÜÇÑ"
_SEM_ACENTO = "AAAAAAEEEEIIIIOOOOOUUUUCN"

NOME_UF = {
    "AC": "ACRE",
    "AL": "ALAGOAS",
    "AP": "AMAPA",
    "AM": "AMAZONAS",
    "BA": "BAHIA",
    "CE": "CEARA",
    "DF": "DISTRITO FEDERAL",
    "ES": "ESPIRITO SANTO",
    "GO": "GOIAS",
    "MA": "MARANHAO",
    "MT": "MATO GROSSO",
    "MS": "MATO GROSSO DO SUL",
    "MG": "MINAS GERAIS",
    "PA": "PARA",
    "PB": "PARAIBA",
    "PR": "PARANA",
    "PE": "PERNAMBUCO",
    "PI": "PIAUI",
    "RJ": "RIO DE JANEIRO",
    "RN": "RIO GRANDE DO NORTE",
    "RS": "RIO GRANDE DO SUL",
    "RO": "RONDONIA",
    "RR": "RORAIMA",
    "SC": "SANTA CATARINA",
    "SP": "SAO PAULO",
    "SE": "SERGIPE",
    "TO": "TOCANTINS",
}

_UF_POR_NOME = {nome: uf for uf, nome in NOME_UF.items()}


def fold(valor: str | None) -> str:
    if not valor:
        return ""
    texto = " ".join(valor.strip().split())
    if not texto:
        return ""
    sem_acento = unicodedata.normalize("NFD", texto)
    sem_acento = "".join(
        caractere for caractere in sem_acento if unicodedata.category(caractere) != "Mn"
    )
    return sem_acento.upper()


def normalizar_uf(valor: str | None) -> str | None:
    texto = fold(valor)
    if not texto:
        return None
    if texto in NOME_UF:
        return texto
    return _UF_POR_NOME.get(texto)


def gravar_estado(valor: str) -> str:
    uf = normalizar_uf(valor)
    if uf:
        return uf
    raise ValueError("Informe a sigla do estado")


def escolher_endereco_principal(enderecos):
    itens = list(enderecos or [])
    if not itens:
        return None
    principais = [endereco for endereco in itens if endereco.is_principal]
    base = principais or itens
    return min(
        base,
        key=lambda endereco: (
            endereco.criado_em is None,
            endereco.criado_em or "",
            endereco.id or "",
        ),
    )


def coluna_comparavel(coluna):
    return func.translate(func.upper(func.trim(coluna)), _ACENTOS, _SEM_ACENTO)


def _ids_endereco_principal():
    ordenacao = (
        case((Endereco.is_principal.is_(True), 0), else_=1),
        Endereco.criado_em.asc(),
        Endereco.id.asc(),
    )
    ranqueados = (
        select(
            Endereco.id.label("endereco_id"),
            func.row_number()
            .over(partition_by=Endereco.usuario_id, order_by=ordenacao)
            .label("posicao"),
        )
    ).subquery()
    return select(ranqueados.c.endereco_id).where(ranqueados.c.posicao == 1)


def condicoes_endereco(estado: str | None, cidade: str | None, *, principal: bool):
    """Condições SQL em Endereco.

    None quando não há filtro. A string "invalido" quando a UF não existe.
    """
    bruto_estado = (estado or "").strip()
    bruto_cidade = (cidade or "").strip()
    if not bruto_estado and not bruto_cidade:
        return None
    uf = normalizar_uf(bruto_estado) if bruto_estado else None
    if bruto_estado and uf is None:
        return "invalido"
    cidade_norm = fold(bruto_cidade)
    condicoes = []
    if principal:
        condicoes.append(Endereco.id.in_(_ids_endereco_principal()))
    if uf:
        condicoes.append(coluna_comparavel(Endereco.estado).in_([uf, NOME_UF[uf]]))
    if cidade_norm:
        condicoes.append(coluna_comparavel(Endereco.cidade) == cidade_norm)
    return condicoes


def consulta_usuarios_no_local(estado: str | None, cidade: str | None):
    """Usuários com qualquer endereço na UF ou cidade.

    A área principal continua sendo a referência do cadastro. As demais
    áreas de atuação também entram na busca.
    """
    condicoes = condicoes_endereco(estado, cidade, principal=False)
    if condicoes is None or condicoes == "invalido":
        return condicoes
    return select(Endereco.usuario_id).where(*condicoes)
