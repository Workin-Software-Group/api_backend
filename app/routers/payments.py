from fastapi import APIRouter, Depends, Request, BackgroundTasks, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession
from app.core.dependencies import get_db, get_current_user
from app.schemas.payment import CreateOrderRequest, CreateOrderResponse
from app.services.payment import PaymentService
from app.integrations.mercadopago.signature import validate_webhook_signature

router = APIRouter()


@router.post("/create-order", response_model=CreateOrderResponse)
async def create_order(
    data: CreateOrderRequest,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(get_current_user),
):
    service = PaymentService(db)
    try:
        payment = await service.create_order(data)
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))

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