from datetime import date, datetime, time, timedelta, timezone

from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.datas import BR_TZ, para_utc
from app.core.responses import AppError
from app.models.models import BloqueioAgenda, OrdemServico, Prestador, Proposta, Solicitacao, Usuario

_STATUS_COM_RESERVA = ("AGUARDANDO_PAGAMENTO", "AGENDADO", "PAGAMENTO_CONFIRMADO", "EM_ANDAMENTO")
_DURACAO_OS = timedelta(hours=1)


async def lock_provider_schedule(db: AsyncSession, prestador_id: str) -> None:
    await db.execute(select(Prestador.id).where(Prestador.id == prestador_id).with_for_update())


async def lock_client_schedule(db: AsyncSession, cliente_id: str) -> None:
    await db.execute(select(Usuario.id).where(Usuario.id == cliente_id).with_for_update())


def intervalo_atendimento(data: date, hora: time | None) -> tuple[datetime, datetime]:
    inicio = para_utc(datetime.combine(data, hora or time.min, tzinfo=BR_TZ))
    fim = (
        inicio + _DURACAO_OS if hora is not None else
        para_utc(datetime.combine(data + timedelta(days=1), time.min, tzinfo=BR_TZ))
    )
    return inicio, fim


async def _ocupados(
    db: AsyncSession,
    inicio: datetime,
    fim: datetime,
    *,
    prestador_id: str | None,
    cliente_id: str | None,
    ordem_id: str | None = None,
    evento_id: str | None = None,
) -> list[tuple[datetime, datetime, str]]:
    filtros_bloqueio = []
    filtros_ordem = []
    if prestador_id is not None:
        filtros_bloqueio.append(BloqueioAgenda.prestador_id == prestador_id)
        filtros_ordem.append(OrdemServico.prestador_id == prestador_id)
    if cliente_id is not None:
        filtros_bloqueio.append(BloqueioAgenda.cliente_id == cliente_id)
        filtros_ordem.append(OrdemServico.cliente_id == cliente_id)
    if not filtros_ordem:
        return []

    bloqueios = select(BloqueioAgenda.inicio, BloqueioAgenda.fim, BloqueioAgenda.titulo).where(
        or_(*filtros_bloqueio), BloqueioAgenda.inicio < fim, BloqueioAgenda.fim > inicio,
    )
    if evento_id is not None:
        bloqueios = bloqueios.where(BloqueioAgenda.id != evento_id)
    ocupados = [
        (a, b, "um compromisso pessoal" if titulo is not None else "um bloqueio")
        for a, b, titulo in await db.execute(bloqueios)
        if a < b
    ]

    ordens = select(
        OrdemServico.data_agendada, OrdemServico.data_inicio, OrdemServico.data_fim, OrdemServico.status,
    ).where(
        or_(*filtros_ordem),
        OrdemServico.status.in_(_STATUS_COM_RESERVA),
        OrdemServico.data_agendada < fim,
        or_(
            OrdemServico.data_fim > inicio,
            and_(
                or_(OrdemServico.data_fim.is_(None), OrdemServico.data_fim <= OrdemServico.data_agendada),
                or_(
                    OrdemServico.data_agendada > inicio - _DURACAO_OS,
                    and_(OrdemServico.status == "EM_ANDAMENTO", OrdemServico.data_inicio > inicio - _DURACAO_OS),
                ),
            ),
        ),
    )
    if ordem_id is not None:
        ordens = ordens.where(OrdemServico.id != ordem_id)
    for agendada, inicio_real, fim_real, status in await db.execute(ordens):
        base = max(agendada, inicio_real) if status == "EM_ANDAMENTO" and inicio_real else agendada
        termino = fim_real if fim_real and fim_real > agendada else base + _DURACAO_OS
        ocupados.append((agendada, termino, "um serviço"))
    return ocupados


async def check_schedule_conflicts(
    db: AsyncSession,
    prestador_id: str | None,
    inicio: datetime,
    fim: datetime,
    *,
    cliente_id: str | None = None,
    ordem_id: str | None = None,
    evento_id: str | None = None,
) -> None:
    if fim <= inicio:
        raise AppError(400, "INVALID_PERIOD", "O fim deve ser depois do início.")

    ocupados = await _ocupados(
        db, inicio, fim, prestador_id=prestador_id, cliente_id=cliente_id,
        ordem_id=ordem_id, evento_id=evento_id,
    )
    if ocupados:
        raise AppError(409, "SCHEDULE_CONFLICT", f"Este horário coincide com {ocupados[0][2]} na agenda.")


async def check_request_availability(
    db: AsyncSession,
    data: date | None,
    hora: time | None,
    *,
    cliente_id: str,
    prestador_id: str | None = None,
) -> None:
    if data is None:
        if hora is not None:
            raise AppError(400, "REQUEST_DATE_REQUIRED", "Escolha a data do atendimento.")
        return
    if hora is not None and (hora.tzinfo is not None or hora.second or hora.microsecond):
        raise AppError(400, "INVALID_REQUEST_TIME", "Informe a hora em HH:MM, no horário de Brasília.")

    agora = datetime.now(timezone.utc).replace(tzinfo=None)
    inicio, fim = intervalo_atendimento(data, hora)
    if (hora is not None and inicio <= agora) or fim <= agora:
        raise AppError(400, "INVALID_REQUEST_DATE", "Escolha uma data e um horário que ainda estejam no futuro.")

    limite_dia = intervalo_atendimento(data, None)[1]
    if fim > limite_dia:
        raise AppError(400, "INVALID_REQUEST_TIME", "O horário precisa deixar uma hora livre dentro da data escolhida.")

    disponivel_desde = max(inicio, agora)
    ocupados = await _ocupados(
        db, disponivel_desde, fim, prestador_id=prestador_id, cliente_id=cliente_id,
    )
    for ocupado_inicio, ocupado_fim, _ in sorted(ocupados):
        if disponivel_desde + _DURACAO_OS <= ocupado_inicio:
            return
        disponivel_desde = max(disponivel_desde, ocupado_fim)
    if disponivel_desde + _DURACAO_OS > fim:
        mensagem = (
            "Este horário conflita com a agenda." if hora is not None else
            "Não há um horário de uma hora disponível nesta data."
        )
        raise AppError(409, "SCHEDULE_CONFLICT", mensagem)


async def check_order_schedule(db: AsyncSession, ordem: OrdemServico, inicio: datetime) -> None:
    if ordem.proposta_id is not None:
        solicitacao = (await db.execute(
            select(Solicitacao.data_atendimento, Solicitacao.hora_atendimento)
            .join(Proposta, Proposta.solicitacao_id == Solicitacao.id)
            .where(Proposta.id == ordem.proposta_id)
        )).first()
        if solicitacao is not None and solicitacao.data_atendimento is not None:
            data, hora = solicitacao
            dia_inicio, dia_fim = intervalo_atendimento(data, None)
            if inicio < dia_inicio or inicio + _DURACAO_OS > dia_fim:
                raise AppError(409, "REQUEST_DATE_REQUIRED", f"Agende o serviço para {data:%d/%m/%Y}, a data solicitada.")
            if hora is not None and inicio != intervalo_atendimento(data, hora)[0]:
                raise AppError(409, "REQUEST_TIME_REQUIRED", f"Agende o serviço para {hora:%H:%M}, o horário solicitado.")

    # As alterações que afetam ambas as agendas travam primeiro o prestador.
    await lock_provider_schedule(db, ordem.prestador_id)
    if ordem.cliente_id is not None:
        await lock_client_schedule(db, ordem.cliente_id)
    await check_schedule_conflicts(db, ordem.prestador_id, inicio, inicio + _DURACAO_OS, ordem_id=ordem.id)
    if ordem.cliente_id is not None:
        try:
            await check_schedule_conflicts(
                db, None, inicio, inicio + _DURACAO_OS, cliente_id=ordem.cliente_id, ordem_id=ordem.id,
            )
        except AppError as exc:
            if exc.error_code != "SCHEDULE_CONFLICT":
                raise
            raise AppError(409, "SCHEDULE_CONFLICT", "O cliente está indisponível neste horário.") from exc
