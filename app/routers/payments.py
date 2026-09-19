from decimal import Decimal
from fastapi import APIRouter, Depends, Request, BackgroundTasks
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from app.core.dependencies import get_db, get_current_user
from app.core.responses import error_response
from app.models.models import OrdemServico, Usuario
from app.schemas.payment import CreateOrderRequest, CreateOrderResponse
from app.services.payment import PaymentService
from app.integrations.mercadopago.signature import validate_webhook_signature

router = APIRouter()


@router.post("/create-order", response_model=CreateOrderResponse)
async def create_order(
    data: CreateOrderRequest,
    db: AsyncSession = Depends(get_db),
    current_user: Usuario = Depends(get_current_user),
):
    result = await db.execute(select(OrdemServico).where(OrdemServico.id == data.ordem_servico_id))
    order = result.scalar_one_or_none()
    if not order:
        return error_response("NOT_FOUND", "Ordem de serviço não encontrada", status_code=404)
    if order.cliente_id != current_user.id:
        return error_response("FORBIDDEN", "Acesso negado", status_code=403)
    if order.valor_final is None or Decimal(str(data.amount)) != Decimal(str(order.valor_final)):
        return error_response(
            "AMOUNT_MISMATCH",
            "O valor informado não confere com o valor da ordem de serviço",
            status_code=400,
        )

    service = PaymentService(db)
    try:
        payment = await service.create_order(data)
    except Exception as e:
        return error_response("PAYMENT_ERROR", str(e), status_code=400)

    return CreateOrderResponse(
        payment_id=str(payment.id),
        mp_order_id=payment.mp_order_id,
        status=payment.status.value,
    )

@router.post("/webhook")
async def webhook(
    request: Request,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
):
    x_signature = request.headers.get("x-signature", "")
    x_request_id = request.headers.get("x-request-id", "")
    body = await request.json()
    data_id = body.get("data", {}).get("id", "")

    validate_webhook_signature(x_signature, x_request_id, data_id)

    raw_payload = await request.body()

    background_tasks.add_task(
        PaymentService(db).process_webhook, data_id, raw_payload.decode()
    )

    return {"status": "received"}