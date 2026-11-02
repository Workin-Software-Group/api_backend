"""Homologação da integração Mercado Pago com credenciais de TESTE.

Usa o mesmo cliente do backend (app.integrations.mercadopago.client) contra a API real
do Mercado Pago em modo teste e confere o que o fluxo de pagamento depende:

  1. criar Pix com chave de idempotência e receber QR Code, copia e cola e expiração;
  2. repetir a criação com a mesma chave e receber a MESMA cobrança;
  3. consultar e cancelar a cobrança;
  4. estorno parcial e total com chave de idempotência (repetir a chave não estorna de novo).
     Pix de teste não pode ser pago, então o estorno usa um pagamento com cartão de teste
     publicado pelo Mercado Pago (titular "APRO" = aprovado).

Recusa rodar com conta que não seja de teste. Uso:
  MERCADOPAGO_ACCESS_TOKEN=... MERCADOPAGO_PUBLIC_KEY=... python scripts/homologar_mercadopago.py
"""
import json
import sys
import time
import urllib.request
import uuid
from datetime import datetime, timedelta, timezone

from app.core.config import settings
from app.integrations.mercadopago.client import MercadoPagoError, mp_client

API = "https://api.mercadopago.com"
FALHAS: list[str] = []


def check(cond: bool, msg: str) -> None:
    print(("  ok    " if cond else "  FALHA ") + msg)
    if not cond:
        FALHAS.append(msg)


def _get(path: str) -> dict:
    req = urllib.request.Request(API + path, headers={"Authorization": f"Bearer {settings.MERCADOPAGO_ACCESS_TOKEN}"})
    return json.load(urllib.request.urlopen(req, timeout=20))


def _post_public(path: str, body: dict) -> dict:
    req = urllib.request.Request(
        f"{API}{path}?public_key={settings.MERCADOPAGO_PUBLIC_KEY}",
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    return json.load(urllib.request.urlopen(req, timeout=20))


def main() -> int:
    conta = _get("/users/me")
    if "test_user" not in (conta.get("tags") or []):
        print("Conta do token NÃO é de teste. Abortado: este script só roda com credenciais de teste.")
        return 2
    print(f"Conta de teste {conta['id']} ({conta['site_id']})\n")
    run = uuid.uuid4().hex[:8]
    payer = {"email": f"comprador.{run}@testuser.com", "first_name": "Cliente", "last_name": "Teste"}

    print("1. Criar Pix")
    key = f"homolog:{run}:pix:1"
    expira = datetime.now(timezone.utc) + timedelta(minutes=30)
    body = {
        "transaction_amount": 102.5,
        "description": "Workin - homologação",
        "payment_method_id": "pix",
        "external_reference": f"homolog-{run}",
        "date_of_expiration": expira.isoformat(timespec="milliseconds"),
        "payer": payer,
    }
    pix = mp_client.create_payment(body, key)
    td = (pix.get("point_of_interaction") or {}).get("transaction_data") or {}
    check(pix.get("status") == "pending", f"status pending (veio {pix.get('status')}/{pix.get('status_detail')})")
    check(bool(td.get("qr_code")), "copia e cola (qr_code) presente")
    check(bool(td.get("qr_code_base64")), "imagem do QR (qr_code_base64) presente")
    check(pix.get("external_reference") == f"homolog-{run}", "external_reference preservado")
    check(float(pix.get("transaction_amount")) == 102.5 and pix.get("currency_id") == "BRL", "valor 102,50 BRL")
    check(bool(pix.get("date_of_expiration")), f"expiração devolvida ({pix.get('date_of_expiration')})")

    print("2. Repetir com a mesma chave de idempotência")
    again = mp_client.create_payment(body, key)
    check(again.get("id") == pix.get("id"), f"mesma cobrança ({pix.get('id')} == {again.get('id')})")

    print("3. Consultar e cancelar")
    got = mp_client.get_payment(str(pix["id"]))
    check(got.get("id") == pix["id"] and got.get("status") == "pending", "consulta devolve a cobrança pendente")
    cancelled = mp_client.cancel_payment(str(pix["id"]))
    check(cancelled.get("status") == "cancelled", f"cancelada (veio {cancelled.get('status')})")
    try:
        mp_client.get_payment("1")
        check(False, "id inexistente deveria falhar")
    except MercadoPagoError as e:
        check(not e.retryable, f"id inexistente: erro {e.status} não é retentável (worker descarta)")

    print("4. Estorno com idempotência (cartão de teste APRO)")
    token = _post_public("/v1/card_tokens", {
        "card_number": "5031433215406351",
        "expiration_month": 11,
        "expiration_year": 2030,
        "security_code": "123",
        "cardholder": {"name": "APRO", "identification": {"type": "CPF", "number": "12345678909"}},
    })
    card = mp_client.create_payment({
        "transaction_amount": 102.5,
        "token": token["id"],
        "description": "Workin - homologação estorno",
        "installments": 1,
        "payment_method_id": "master",
        "external_reference": f"homolog-{run}-cartao",
        "payer": {**payer, "identification": {"type": "CPF", "number": "12345678909"}},
    }, f"homolog:{run}:cartao")
    check(card.get("status") == "approved", f"pagamento de teste aprovado (veio {card.get('status')}/{card.get('status_detail')})")
    if card.get("status") == "approved":
        pid = str(card["id"])
        r1 = mp_client.refund_payment(pid, "41.00", f"refund:{run}:0.00:41.00")
        r1b = mp_client.refund_payment(pid, "41.00", f"refund:{run}:0.00:41.00")
        check(r1.get("id") == r1b.get("id"), f"repetir a chave devolve o mesmo estorno ({r1.get('id')})")
        time.sleep(2)
        p = mp_client.get_payment(pid)
        check(float(p.get("transaction_amount_refunded") or 0) == 41.0, f"estornado 41,00 uma vez só (veio {p.get('transaction_amount_refunded')})")
        check(p.get("status") == "approved", f"parcial mantém approved (veio {p.get('status')}/{p.get('status_detail')})")
        mp_client.refund_payment(pid, "61.50", f"refund:{run}:41.00:61.50")
        time.sleep(2)
        p = mp_client.get_payment(pid)
        check(p.get("status") == "refunded", f"após estornar o restante fica refunded (veio {p.get('status')})")
        check(bool(p.get("fee_details") is not None), f"fee_details disponível para registrar a tarifa ({p.get('fee_details')})")

    print(f"\n{'HOMOLOGAÇÃO OK' if not FALHAS else str(len(FALHAS)) + ' FALHA(S)'}")
    return 1 if FALHAS else 0


if __name__ == "__main__":
    sys.exit(main())
