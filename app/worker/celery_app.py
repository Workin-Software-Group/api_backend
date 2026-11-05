"""Fila de tarefas (Celery + Redis): processamento de webhooks e jobs periódicos de pagamento.

Worker: celery -A app.worker.celery_app worker --loglevel=info --concurrency=2
Agendador: celery -A app.worker.celery_app beat --loglevel=info
"""
from celery import Celery

from app.core.config import settings

celery_app = Celery("workin", broker=settings.celery_broker_url, include=["app.worker.tasks"])

celery_app.conf.update(
    task_serializer="json",
    accept_content=["json"],
    timezone="UTC",
    enable_utc=True,
    task_ignore_result=True,
    # Confirma a mensagem só depois de processar: se o worker cair no meio, a tarefa volta para a fila.
    # As tarefas são idempotentes, então reprocessar é seguro.
    task_acks_late=True,
    task_reject_on_worker_lost=True,
    worker_prefetch_multiplier=1,
    broker_connection_retry_on_startup=True,
    broker_transport_options={"visibility_timeout": 3600},
    beat_schedule={
        "batimento-do-worker": {
            "task": "app.worker.tasks.worker_heartbeat",
            "schedule": 60.0,
        },
        "alertar-problemas-de-pagamento": {
            "task": "app.worker.tasks.alert_payment_problems",
            "schedule": 600.0,
        },
        "avisar-saques-pendentes": {
            "task": "app.worker.tasks.alert_pending_withdrawals",
            "schedule": 300.0,
        },
        "reconciliar-pagamentos": {
            "task": "app.worker.tasks.reconcile_payments",
            "schedule": 300.0,
        },
        "lembrar-e-cancelar-os-sem-pagamento": {
            "task": "app.worker.tasks.remind_and_expire_unpaid_orders",
            "schedule": 900.0,
        },
        "liberar-pagamentos-vencidos": {
            "task": "app.worker.tasks.auto_release_orders",
            "schedule": 1800.0,
        },
    },
)
