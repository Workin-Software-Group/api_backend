"""Alertas operacionais por e-mail (ALERT_EMAILS).

Saúde do worker: o beat agenda `worker_heartbeat` a cada minuto e o worker grava no Redis a hora e a
impressão digital do próprio código. A vigia roda na API, porque um worker parado não avisa da própria
queda: sem batimento = worker ou beat parados; impressão digital diferente = worker com código antigo.

Cada alerta repete no máximo a cada `repetir_em` segundos (trava no Redis), então os dois processos
da API e as rodadas seguidas da tarefa não duplicam e-mail.
"""
import asyncio
import functools
import hashlib
import json
import logging
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional

import redis
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.datas import horario_br
from app.core.email.service import send_ops_alert
from app.models.models import (
    Carteira,
    ContaBancaria,
    LogAtividade,
    OrdemServico,
    Payment,
    PaymentStatus,
    Saque,
    Transacao,
    Usuario,
)
from app.services.pix_keys import mask_key

logger = logging.getLogger(__name__)

HEARTBEAT_KEY = "monitor:worker:heartbeat"
HEARTBEAT_TTL_SECONDS = 300
_EM_ALERTA_KEY = "monitor:worker:em_alerta"

WATCHDOG_INTERVAL_SECONDS = 120
# Duas leituras seguidas com problema: um deploy recria os containers e não deve gerar alerta.
WATCHDOG_FAILURES_TO_ALERT = 2
WORKER_REPEAT_SECONDS = 3600
PAYMENT_REPEAT_SECONDS = 86400
# Saque ainda não aprovado volta no e-mail do dia seguinte: a transferência é manual e tem prazo.
WITHDRAWAL_REPEAT_SECONDS = 86400

# Falha do estorno automático de Pix duplicado: dá tempo de a reconciliação tentar de novo.
UNCAPTURED_GRACE_MINUTES = 30

_ACOES_PAGAMENTO = {
    "PAGAMENTO_DIVERGENTE": "Resposta do Mercado Pago não bate com a cobrança (id, referência ou valor)",
    "PAGAMENTO_ESTORNADO_EXTERNAMENTE": "Estorno ou contestação feito fora da plataforma, com valor ainda retido",
}

_APP_DIR = Path(__file__).resolve().parent.parent

_redis_client: Optional[redis.Redis] = None
_enviados_sem_redis: dict[str, float] = {}


def _redis() -> redis.Redis:
    # Cliente síncrono: o worker roda cada tarefa em um event loop novo, e as chamadas são instantâneas.
    global _redis_client
    if _redis_client is None:
        _redis_client = redis.Redis.from_url(settings.REDIS_URL, decode_responses=True, socket_timeout=5)
    return _redis_client


@functools.cache
def code_fingerprint() -> str:
    """Impressão digital de todo o código do backend: API e worker precisam ter a mesma."""
    digest = hashlib.sha256()
    for path in sorted(_APP_DIR.rglob("*.py")):
        digest.update(path.read_bytes())
    return digest.hexdigest()[:12]


def record_heartbeat() -> None:
    payload = json.dumps({"ts": int(time.time()), "fingerprint": code_fingerprint()})
    _redis().set(HEARTBEAT_KEY, payload, ex=HEARTBEAT_TTL_SECONDS)


def worker_problem() -> Optional[str]:
    """Descreve o que há de errado com worker/beat, ou None se estiver tudo certo."""
    try:
        raw = _redis().get(HEARTBEAT_KEY)
    except redis.RedisError:
        return "O Redis não responde: a fila de tarefas está parada."
    if raw is None:
        return (
            "O worker ou o beat pararam: nenhum batimento nos últimos "
            f"{HEARTBEAT_TTL_SECONDS // 60} minutos. Pix pago não está sendo confirmado pelo webhook."
        )
    if json.loads(raw).get("fingerprint") != code_fingerprint():
        return (
            "O worker está rodando uma versão de código diferente da API. "
            "Reconstrua os containers: docker compose up -d --build --force-recreate backend worker beat"
        )
    return None


def _claim(chave: str, repetir_em: int) -> bool:
    """True se este alerta ainda não foi enviado dentro da janela."""
    try:
        return bool(_redis().set(f"monitor:alerta:{chave}", "1", nx=True, ex=repetir_em))
    except redis.RedisError:
        # Sem Redis ainda precisamos avisar; cada processo controla a própria janela.
        agora = time.time()
        if agora - _enviados_sem_redis.get(chave, 0) < repetir_em:
            return False
        _enviados_sem_redis[chave] = agora
        return True


def _release(chave: str) -> None:
    try:
        _redis().delete(f"monitor:alerta:{chave}")
    except redis.RedisError:
        pass
    _enviados_sem_redis.pop(chave, None)


async def send_alert(assunto: str, linhas: list[str]) -> bool:
    destinatarios = settings.alert_recipients
    if not destinatarios:
        logger.error("Alerta sem destinatário (configure ALERT_EMAILS): %s | %s", assunto, linhas)
        return False
    enviados = [await send_ops_alert(to, assunto, linhas) for to in destinatarios]
    return any(enviados)


async def check_worker_once(falhas_seguidas: int) -> int:
    """Uma rodada da vigia. Recebe e devolve quantas leituras seguidas tiveram problema."""
    problema = await asyncio.to_thread(worker_problem)
    if problema is None:
        try:
            voltou = await asyncio.to_thread(_redis().delete, _EM_ALERTA_KEY)
        except redis.RedisError:
            voltou = 0
        if voltou:
            _release("worker")
            await send_alert("Workin: worker voltou ao normal", ["O worker e o beat estão funcionando de novo."])
        return 0

    falhas_seguidas += 1
    logger.warning("Vigia do worker: %s", problema)
    if falhas_seguidas >= WATCHDOG_FAILURES_TO_ALERT and _claim("worker", WORKER_REPEAT_SECONDS):
        try:
            await asyncio.to_thread(_redis().set, _EM_ALERTA_KEY, "1")
        except redis.RedisError:
            pass
        await send_alert("Workin: problema no worker de pagamentos", [problema])
    return falhas_seguidas


async def watch_worker() -> None:
    """Laço da vigia, iniciado pela API. Nunca deixa uma falha derrubar o processo."""
    falhas = 0
    while True:
        await asyncio.sleep(WATCHDOG_INTERVAL_SECONDS)
        try:
            falhas = await check_worker_once(falhas)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Vigia do worker falhou nesta rodada")


async def payment_problems(db: AsyncSession, agora: datetime) -> list[tuple[str, str]]:
    """(chave de repetição, descrição) de cada problema de pagamento que precisa de uma pessoa."""
    problemas: list[tuple[str, str]] = []

    logs = await db.execute(
        select(LogAtividade).where(
            LogAtividade.acao.in_(list(_ACOES_PAGAMENTO)),
            LogAtividade.criado_em >= agora - timedelta(days=1),
        )
    )
    for log in logs.scalars().all():
        problemas.append((f"{log.acao}:{log.entidade_id}", f"{_ACOES_PAGAMENTO[log.acao]}. Cobrança {log.entidade_id}."))

    limite = agora - timedelta(minutes=UNCAPTURED_GRACE_MINUTES)
    sem_estorno = await db.execute(
        select(Payment.id, OrdemServico.codigo_os)
        .join(OrdemServico, OrdemServico.id == Payment.order_id)
        .where(
            Payment.status == PaymentStatus.APPROVED,
            Payment.capturado.is_(False),
            Payment.aprovado_em <= limite,
        )
    )
    for payment_id, codigo_os in sem_estorno.all():
        problemas.append((
            f"sem_estorno:{payment_id}",
            f"Pix duplicado da {codigo_os} ainda não foi estornado automaticamente. Cobrança {payment_id}.",
        ))

    reembolsos = await db.execute(
        select(Transacao.id, OrdemServico.codigo_os)
        .join(OrdemServico, OrdemServico.id == Transacao.ordem_servico_id)
        .where(Transacao.tipo == "REEMBOLSO", Transacao.status == "PENDENTE")
    )
    for transacao_id, codigo_os in reembolsos.all():
        problemas.append((
            f"reembolso_pendente:{transacao_id}",
            f"Reembolso da {codigo_os} aguarda ação manual no gateway. Transação {transacao_id}.",
        ))

    # Numa consulta só, para os dois valores virem do mesmo instante.
    conferencia = await db.execute(
        select(
            select(func.coalesce(func.sum(Carteira.saldo_bloqueado), 0)).scalar_subquery(),
            select(func.coalesce(func.sum(Transacao.valor_prestador), 0))
            .where(Transacao.tipo == "PAGAMENTO", Transacao.status == "RETIDO")
            .scalar_subquery(),
        )
    )
    bloqueado, retido = conferencia.one()
    if bloqueado != retido:
        problemas.append((
            "conciliacao",
            f"Conferência financeira não fecha: R$ {bloqueado} bloqueados nas carteiras e R$ {retido} retidos nas transações.",
        ))
    return problemas


async def report_payment_problems(db: AsyncSession, agora: datetime) -> int:
    """Envia um único e-mail com os problemas novos. Retorna quantos foram informados."""
    novos = [texto for chave, texto in await payment_problems(db, agora) if _claim(chave, PAYMENT_REPEAT_SECONDS)]
    if novos:
        await send_alert("Workin: pagamentos precisam de atenção", novos)
    return len(novos)


async def report_pending_withdrawals(db: AsyncSession) -> int:
    """Avisa dos saques que aguardam a transferência manual. Retorna quantos foram informados."""
    resultado = await db.execute(
        select(Saque, Usuario.nome, ContaBancaria.tipo_chave_pix, ContaBancaria.chave_pix)
        .join(Usuario, Usuario.id == Saque.usuario_id)
        .outerjoin(ContaBancaria, ContaBancaria.id == Saque.conta_bancaria_id)
        .where(Saque.status == "SOLICITADO")
        .order_by(Saque.solicitado_em)
    )
    novos: list[tuple[str, str]] = []
    for saque, nome, tipo_chave, chave in resultado.all():
        if not _claim(f"saque:{saque.id}", WITHDRAWAL_REPEAT_SECONDS):
            continue
        # O e-mail só identifica o saque: a chave completa fica no gestor.
        destino = mask_key(tipo_chave, chave) if tipo_chave and chave else "chave não informada"
        valor = f"{saque.valor:.2f}".replace(".", ",")
        novos.append((
            f"saque:{saque.id}",
            f"R$ {valor} para {nome} (Pix {destino}), pedido em {horario_br(saque.solicitado_em)}. Saque {saque.id}.",
        ))
    if not novos:
        return 0

    prazo = f"Faça o Pix e conclua no gestor em até {settings.WITHDRAWAL_SLA_BUSINESS_DAYS} dias úteis do pedido."
    if not await send_alert("Workin: saque aguardando transferência", [texto for _, texto in novos] + [prazo]):
        # Sem isso a falha do envio esconderia o saque até o dia seguinte; assim a próxima rodada tenta de novo.
        for chave_alerta, _ in novos:
            _release(chave_alerta)
        return 0
    return len(novos)
