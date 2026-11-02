def _digito(base: str) -> int:
    # pesos decrescentes de len(base)+1 até 2
    soma = sum(int(c) * p for c, p in zip(base, range(len(base) + 1, 1, -1)))
    resto = soma % 11
    return 0 if resto < 2 else 11 - resto


def cpf_valido(cpf: str) -> bool:
    """Espera só dígitos ASCII (sem máscara). Não aceita sequências repetidas."""
    # isascii: str.isdigit() aceita '²' e dígitos árabes, que int() depois rejeita/aceita de forma inconsistente
    if len(cpf) != 11 or not (cpf.isascii() and cpf.isdigit()) or cpf == cpf[0] * 11:
        return False
    d1 = _digito(cpf[:9])
    return int(cpf[9]) == d1 and int(cpf[10]) == _digito(cpf[:9] + str(d1))


def validar_cpf(cpf: str) -> None:
    from app.core.responses import AppError  # import tardio: o validador puro não depende do FastAPI

    if not cpf_valido(cpf):
        raise AppError(422, "CPF_INVALID", "CPF inválido", "cpf")
