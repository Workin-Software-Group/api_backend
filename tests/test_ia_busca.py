from types import SimpleNamespace

from app.routers.ia import _ordenar_prestadores, _provider_line, _termos_da_busca


def _prestador(
    nome,
    descricao="",
    avaliacao=0,
    servicos=None,
    certificados=None,
    enderecos=None,
):
    return SimpleNamespace(
        descricao=descricao,
        avaliacao=avaliacao,
        total_avaliacoes=0,
        servicos=servicos or [],
        certificados=certificados or [],
        usuario=SimpleNamespace(nome=nome, enderecos=enderecos or []),
    )


def _servico(titulo="", descricao="", categoria=None):
    return SimpleNamespace(
        is_ativo=True,
        titulo=titulo,
        descricao=descricao,
        categoria=SimpleNamespace(nome=categoria) if categoria else None,
        preco_base=None,
    )


def test_bio_pesa_mais_que_nota_e_descarta_quem_nao_combina():
    compativel = _prestador(
        "Joao",
        descricao="Instalo chuveiro eletrico residencial",
        avaliacao=3,
        servicos=[_servico(titulo="Manutencao")],
    )
    outro = _prestador(
        "Maria",
        descricao="Pinto paredes",
        avaliacao=5,
        servicos=[_servico(titulo="Pintura", categoria="Pintura")],
    )

    ordenados = _ordenar_prestadores([outro, compativel], _termos_da_busca("trocar chuveiro"))

    assert ordenados == [compativel]


def test_sem_termo_util_mantem_a_ordem_por_nota():
    primeiro = _prestador("Ana", avaliacao=5)
    segundo = _prestador("Bia", avaliacao=4)

    assert _ordenar_prestadores([primeiro, segundo], _termos_da_busca("oi")) == [
        primeiro,
        segundo,
    ]


def test_linha_informa_bio_cidade_e_certificado():
    prestador = _prestador(
        "Ana",
        descricao="Eletricista residencial",
        servicos=[_servico(titulo="Troca de tomada", categoria="Eletricista")],
        certificados=[
            SimpleNamespace(
                status="APROVADO",
                categoria=SimpleNamespace(nome="Eletricista"),
            ),
            SimpleNamespace(status="PENDENTE", categoria=SimpleNamespace(nome="Encanador")),
        ],
        enderecos=[
            SimpleNamespace(id="1", cidade="Campinas", estado="SP", is_principal=True, criado_em=None),
            SimpleNamespace(id="2", cidade="Valinhos", estado="SP", is_principal=False, criado_em=None),
        ],
    )

    linha = _provider_line(prestador)

    assert "bio: Eletricista residencial" in linha
    assert "Campinas, SP" in linha
    assert "Valinhos" not in linha
    assert "certificados: Eletricista" in linha
    assert "Encanador" not in linha
