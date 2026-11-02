"""Homologação da integração Mercado Pago (API de Orders) com credenciais de TESTE.

Usa o mesmo cliente do backend (app.integrations.mercadopago.client) contra a API real do
Mercado Pago em modo teste e confere o que o fluxo de pagamento depende:

  1. criar order Pix e receber QR Code, copia e cola e expiração;
  2. repetir a criação com a mesma chave de idempotência: nunca cria uma segunda order
     (devolve a mesma ou 409, e a busca por external_reference recupera a original);
  3. consultar e cancelar;
  4. order de um pagador "APRO" (aprovada automaticamente no sandbox): aprovação, estorno
     parcial (repetir a chave não estorna de novo) e estorno do restante.

Segurança: a primeira order criada precisa ter o ticket_url de sandbox; se não tiver (credencial
de produção), ela é cancelada e o script para antes de qualquer outra operação.

Uso (na raiz do backend):
  MERCADOPAGO_ACCESS_TOKEN=APP_USR-... DATABASE_URL=postgresql+asyncpg://u:p@localhost/db \
    python scripts/homologar_mercadopago.py
"""
import sys
import time
import uuid

from app.integrations.mercadopago.client import MercadoPagoError, mp_client, parse_order
from app.services.payment import map_order_status

FALHAS: list[str] = []


def check(cond: bool, msg: str) -> None:
    print(("  ok    " if cond else "  FALHA ") + msg)
    if not cond:
        FALHAS.append(msg)


def _order_body(ref: str, valor: str, first_name: str) -> dict:
    return {
        "type": "online",
        "processing_mode": "automatic",
        "total_amount": valor,
        "external_reference": ref,
        "description": "Workin homologacao",
        "payer": {"email": "test_user_br@testuser.com", "first_name": first_name},
        "transactions": {"payments": [{
            "amount": valor,
            "payment_method": {"id": "pix", "type": "bank_transfer"},
            "expiration_time": "PT30M",
        }]},
    }


def _esperar(order_id: str, status: str, segundos: int = 90):
    fim = time.time() + segundos
    while True:
        state = parse_order(mp_client.get_order(order_id))
        if state.status == status or time.time() > fim:
            return state
        time.sleep(5)


def main() -> int:
    run = uuid.uuid4().hex[:8]

    print("1. Criar order Pix")
    ref = f"homolog-{run}-pix"
    key = f"homolog:{run}:pix"
    criada = mp_client.create_order(_order_body(ref, "102.50", "Cliente"), key)
    state = parse_order(criada)
    if "sandbox" not in (state.ticket_url or ""):
        mp_client.cancel_order(state.order_id, f"homolog:{run}:abort")
        print("A order não é de sandbox (credencial de produção?). Cancelada; homologação abortada.")
        return 2
    check(state.status == "action_required" and state.status_detail == "waiting_transfer",
          f"Pix aguardando pagamento (veio {state.status}/{state.status_detail})")
    check(map_order_status(state.status, state.status_detail).value == "pending", "backend lê como pendente")
    check(bool(state.qr_code) and bool(state.qr_code_base64), "copia e cola e imagem do QR presentes")
    check(state.external_reference == ref and str(state.total_amount) == "102.50", "referência e valor preservados")
    check(bool(state.payment_id) and state.payment_id.startswith("PAY"), f"id do pagamento ({state.payment_id})")
    check(state.expires_at is not None, f"expiração devolvida ({state.expires_at})")

    print("2. Repetir a criação com a mesma chave")
    try:
        again = parse_order(mp_client.create_order(_order_body(ref, "102.50", "Cliente"), key))
        check(again.order_id == state.order_id, f"mesma order devolvida ({again.order_id})")
    except MercadoPagoError as e:
        check(e.code == "idempotency_key_already_used", f"409 de chave já usada (veio {e.status}/{e.code})")
        found = mp_client.find_order_by_reference(ref)
        check(found is not None and found.get("id") == state.order_id, "busca por external_reference recupera a order")

    print("3. Consultar e cancelar")
    got = parse_order(mp_client.get_order(state.order_id))
    check(got.order_id == state.order_id and got.status == "action_required", "consulta devolve a order pendente")
    cancelada = parse_order(mp_client.cancel_order(state.order_id, f"homolog:{run}:cancel"))
    check(map_order_status(cancelada.status, cancelada.status_detail).value == "cancelled",
          f"cancelada (veio {cancelada.status}/{cancelada.status_detail})")
    try:
        mp_client.get_order("ORD00000000000000000000000000")
        check(False, "order inexistente deveria falhar")
    except MercadoPagoError as e:
        check(not e.retryable, f"order inexistente: erro {e.status} não é retentável (worker descarta)")

    print("4. Aprovação (pagador APRO) e estornos")
    ref_apro = f"homolog-{run}-apro"
    apro = parse_order(mp_client.create_order(_order_body(ref_apro, "102.50", "APRO"), f"homolog:{run}:apro"))
    paga = _esperar(apro.order_id, "processed")
    check(map_order_status(paga.status, paga.status_detail).value == "approved",
          f"order aprovada (veio {paga.status}/{paga.status_detail})")
    if paga.status == "processed":
        k1 = f"refund:{run}:0.00:41.00"
        r1 = parse_order(mp_client.refund_order(apro.order_id, k1, paga.payment_id, "41.00"))
        try:
            r1b = parse_order(mp_client.refund_order(apro.order_id, k1, paga.payment_id, "41.00"))
            check(r1b.refund_ids[-1:] == r1.refund_ids[-1:], "repetir a chave devolve o mesmo estorno")
        except MercadoPagoError as e:
            check(e.code == "idempotency_key_already_used", f"repetir a chave não estorna de novo ({e.status}/{e.code})")
        time.sleep(3)
        parcial = parse_order(mp_client.get_order(apro.order_id))
        check(str(parcial.refunded_amount) == "41.00", f"estornado 41,00 uma vez só (veio {parcial.refunded_amount})")
        check(map_order_status(parcial.status, parcial.status_detail).value == "approved",
              f"parcial mantém aprovado (veio {parcial.status}/{parcial.status_detail})")
        mp_client.refund_order(apro.order_id, f"refund:{run}:41.00:61.50", paga.payment_id, "61.50")
        time.sleep(3)
        total = parse_order(mp_client.get_order(apro.order_id))
        check(map_order_status(total.status, total.status_detail).value == "refunded",
              f"após estornar o restante fica estornado (veio {total.status}/{total.status_detail})")

    print(f"\n{'HOMOLOGAÇÃO OK' if not FALHAS else str(len(FALHAS)) + ' FALHA(S)'}")
    return 1 if FALHAS else 0


if __name__ == "__main__":
    sys.exit(main())
