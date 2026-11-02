from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.datas import horario_br
from app.models.models import Chat, OrdemServico
from app.services.notifications import notify, prestador_usuario_id


async def confirm_order_payment(
    db: AsyncSession,
    order: OrdemServico,
) -> Chat:
    """Confirma o pagamento: a OS já tem data (o prestador agenda antes) e passa a AGENDADO.

    Garante o chat da OS (criado junto com ela; aqui só cobre OS antigas).
    """
    if order.status == "AGUARDANDO_PAGAMENTO":
        order.status = "AGENDADO"
        quando = f" para {horario_br(order.data_agendada)}" if order.data_agendada else ""
        notify(
            db, await prestador_usuario_id(db, order.prestador_id), "PAGAMENTO_RECEBIDO",
            "Pagamento confirmado",
            f"O cliente pagou a {order.codigo_os}. O serviço está confirmado{quando}.",
            "ordem_prestador", order.id,
        )

    chat_result = await db.execute(
        select(Chat).where(Chat.ordem_servico_id == order.id)
    )
    chat = chat_result.scalar_one_or_none()
    if chat is None:
        chat = Chat(ordem_servico_id=order.id)
        db.add(chat)
        await db.flush()

    return chat
