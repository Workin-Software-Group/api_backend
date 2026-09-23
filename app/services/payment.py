import uuid
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from app.integrations.mercadopago.client import mp_client
from app.models.models import OrdemServico, Payment, PaymentStatus
from app.schemas.payment import CreateOrderRequest
from app.services.order_lifecycle import confirm_order_payment


class PaymentService:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def create_order(self, data: CreateOrderRequest) -> Payment:
        idempotency_key = str(uuid.uuid4())

        order_data = {
            "type": "online",
            "processing_mode": "automatic",
            "external_reference": data.ordem_servico_id,
            "total_amount": str(data.amount),
            "payer": {"email": data.payer_email},
            "transactions": {
                "payments": [
                    {
                        "amount": str(data.amount),
                        "payment_method": {
                            "id": "pix",
                            "type": "bank_transfer",
                        },
                    }
                ]
            },
        }

        mp_response = mp_client.create_order(order_data, idempotency_key)

        payment = Payment(
            id=str(uuid.uuid4()),
            order_id=data.ordem_servico_id,
            mp_order_id=mp_response["id"],
            status=PaymentStatus.PENDING,
            amount=data.amount,
        )
        self.db.add(payment)
        await self.db.commit()
        await self.db.refresh(payment)
        return payment

    async def process_webhook(self, mp_payment_id: str, raw_payload: str):
        payment_info = mp_client.get_payment(mp_payment_id)
        external_reference = payment_info.get("external_reference")
        status = payment_info.get("status")

        if not external_reference:
            return

        result = await self.db.execute(
            select(Payment).where(Payment.order_id == external_reference)
        )
        payment = result.scalar_one_or_none()

        if not payment:
            return  # TODO: logar alerta — pagamento não encontrado localmente

        if payment.status.value != status:
            payment.status = self._map_status(status)
            payment.raw_webhook_payload = raw_payload
            if payment.status == PaymentStatus.APPROVED:
                order_result = await self.db.execute(
                    select(OrdemServico).where(OrdemServico.id == payment.order_id)
                )
                order = order_result.scalar_one_or_none()
                if order:
                    await confirm_order_payment(self.db, order)
            await self.db.commit()

            # TODO: disparar efeitos de domínio (ex: liberar pedido, notificar usuário)

    @staticmethod
    def _map_status(mp_status: str) -> PaymentStatus:
        mapping = {
            "approved": PaymentStatus.APPROVED,
            "rejected": PaymentStatus.REJECTED,
            "cancelled": PaymentStatus.CANCELLED,
            "refunded": PaymentStatus.REFUNDED,
        }
        return mapping.get(mp_status, PaymentStatus.PENDING)
