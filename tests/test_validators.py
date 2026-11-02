import random

from app.core.validators import _digito, cpf_valido


def _gerar(base9: str) -> str:
    d1 = _digito(base9)
    return base9 + str(d1) + str(_digito(base9 + str(d1)))


def test_validos_conhecidos():
    for cpf in ("52998224725", "11144477735", "12345678909", "39053344705"):
        assert cpf_valido(cpf), cpf


def test_digitos_repetidos():
    for d in "0123456789":
        assert not cpf_valido(d * 11)


def test_formato():
    for cpf in ("", "1234567812", "123456789012", "529.982.247-25", " 52998224725",
                "52998224725\n", "5299822472a", "5299822472²", "٥٢٩٩٨٢٢٤٧٢٥"):
        assert not cpf_valido(cpf), repr(cpf)


def test_digito_verificador_errado():
    assert not cpf_valido("52998224724")
    assert not cpf_valido("52998224735")


def _referencia(cpf: str) -> bool:
    # implementação independente (mesma do validador Dart do app)
    if len(cpf) != 11 or not cpf.isdigit() or cpf == cpf[0] * 11:
        return False
    n = [int(c) for c in cpf]
    for k, fator in ((9, 10), (10, 11)):
        r = sum(n[i] * (fator - i) for i in range(k)) % 11
        if n[k] != (0 if r < 2 else 11 - r):
            return False
    return True


def test_concorda_com_referencia_e_gerados_sao_validos():
    rng = random.Random(1)
    detectados = total = 0
    for _ in range(5000):
        base = "".join(rng.choice("0123456789") for _ in range(9))
        cpf = _gerar(base)
        assert cpf_valido(cpf) == _referencia(cpf)
        if cpf == cpf[0] * 11:
            continue
        assert cpf_valido(cpf), cpf
        i = rng.randrange(11)
        errado = cpf[:i] + str((int(cpf[i]) + rng.randint(1, 9)) % 10) + cpf[i + 1:]
        assert cpf_valido(errado) == _referencia(errado), errado
        total += 1
        detectados += not cpf_valido(errado)
    # resto 0 e 1 geram o mesmo dígito (0), então nem todo erro de 1 dígito é detectável
    assert detectados / total > 0.9
