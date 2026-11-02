import unittest
from unittest.mock import patch

import httpx

from app.integrations.mercadopago import client as mp


def _resp(status, json=None):
    return httpx.Response(status, json=json, request=httpx.Request("POST", "https://api.mercadopago.com/x"))


class ClientTests(unittest.TestCase):
    def setUp(self):
        for p in (patch.object(mp.settings, "MERCADOPAGO_ACCESS_TOKEN", "APP_USR-teste"),
                  patch.object(mp.time, "sleep", lambda *_: None)):
            p.start()
            self.addCleanup(p.stop)

    def test_retries_temporary_failure_with_same_idempotency_key(self):
        respostas = [_resp(500, {"errors": [{"code": "internal_error"}]}), _resp(201, {"id": "ORD01"})]
        with patch.object(mp.httpx, "request", side_effect=respostas) as req:
            result = mp.MercadoPagoClient().create_order({"type": "online"}, "pix:os:1")

        self.assertEqual(result, {"id": "ORD01"})
        self.assertEqual(req.call_count, 2)
        chaves = {c.kwargs["headers"]["X-Idempotency-Key"] for c in req.call_args_list}
        self.assertEqual(chaves, {"pix:os:1"})

    def test_does_not_retry_definitive_error_and_exposes_code(self):
        erro = _resp(409, {"errors": [{"code": "cannot_cancel_order", "message": "nao pode"}]})
        with patch.object(mp.httpx, "request", return_value=erro) as req:
            with self.assertRaises(mp.MercadoPagoError) as ctx:
                mp.MercadoPagoClient().cancel_order("ORD01", "cancel:1")

        self.assertEqual(req.call_count, 1)
        self.assertEqual((ctx.exception.status, ctx.exception.code), (409, "cannot_cancel_order"))
        self.assertFalse(ctx.exception.retryable)

    def test_network_failure_is_retryable_after_all_attempts(self):
        with patch.object(mp.httpx, "request", side_effect=httpx.ConnectError("x")) as req:
            with self.assertRaises(mp.MercadoPagoError) as ctx:
                mp.MercadoPagoClient().get_order("ORD01")
        self.assertEqual(req.call_count, 3)
        self.assertTrue(ctx.exception.retryable)

    def test_refund_body_full_vs_partial(self):
        with patch.object(mp.httpx, "request", return_value=_resp(201, {"id": "ORD01"})) as req:
            mp.MercadoPagoClient().refund_order("ORD01", "k1")
            mp.MercadoPagoClient().refund_order("ORD01", "k2", "PAY01", "41.00")

        total, parcial = req.call_args_list
        self.assertIsNone(total.kwargs["json"])
        self.assertEqual(parcial.kwargs["json"], {"transactions": [{"id": "PAY01", "amount": "41.00"}]})
        self.assertTrue(total.args[1].endswith("/v1/orders/ORD01/refund"))

    def test_refuses_without_token(self):
        with patch.object(mp.settings, "MERCADOPAGO_ACCESS_TOKEN", ""):
            with self.assertRaises(mp.MercadoPagoError):
                mp.MercadoPagoClient().get_order("ORD01")


if __name__ == "__main__":
    unittest.main()
