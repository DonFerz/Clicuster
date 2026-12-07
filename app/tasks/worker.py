"""Воркер фоновых задач (ARQ + Redis).

ОБНОВЛЕНО 26.11.2026 (доведение до MVP): раньше это была заглушка
`while True: sleep(3600)` — напоминания не отправлялись никогда.

Как работает:
  * ARQ слушает очередь в Redis и по cron-расписанию запускает задачи;
  * `send_reminders` — раз в 10 минут: собирает записи, до которых осталось
    меньше REMINDER_HOURS_BEFORE, и отправляет email/Telegram;
  * `cleanup_reminders` — раз в час: помечает прошедшие записи, чтобы они
    не попадали в выборку должников.

Запуск:
    python -m app.tasks.worker

Если Redis выключен (REDIS_ENABLED=false), воркер завершится с понятным
сообщением — в dev-режиме напоминания можно вызвать вручную:
    python -m app.tasks.worker --run-once
"""

from __future__ import annotations

import asyncio
import logging
import sys

from arq import cron
from arq.connections import RedisSettings

from app.config import settings
from app.database import async_session_maker, dispose_engine
from app.tasks.jobs import cleanup_stale_reminders, send_due_reminders

logging.basicConfig(
    level=getattr(logging, settings.LOG_LEVEL, logging.INFO),
    format="%(asctime)s %(levelname)-8s [worker] %(message)s",
)
logger = logging.getLogger(__name__)


# ─────────── Задачи ───────────

async def send_reminders(ctx: dict) -> dict[str, int]:
    """Задача: отправить назревшие напоминания."""
    async with async_session_maker() as session:
        return await send_due_reminders(session)


async def cleanup_reminders(ctx: dict) -> int:
    """Задача: пометить прошедшие записи как «напоминание не нужно»."""
    async with async_session_maker() as session:
        return await cleanup_stale_reminders(session)


async def startup(ctx: dict) -> None:
    logger.info(
        "Worker started (notifications=%s, reminders %s h before)",
        settings.NOTIFICATIONS_ENABLED,
        settings.REMINDER_HOURS_BEFORE,
    )


async def shutdown(ctx: dict) -> None:
    await dispose_engine()
    logger.info("Worker stopped")


class WorkerSettings:
    """Настройки ARQ-воркера (см. документацию arq)."""

    functions = [send_reminders, cleanup_reminders]
    cron_jobs = [
        # Каждые 10 минут — напоминания; минута 3, чтобы не совпадать с
        # другими задачами по времени.
        cron(send_reminders, minute={3, 13, 23, 33, 43, 53}),
        cron(cleanup_reminders, minute=7),
    ]
    on_startup = startup
    on_shutdown = shutdown
    redis_settings = RedisSettings.from_dsn(settings.REDIS_URL)
    max_jobs = 10
    job_timeout = 300


# ─────────── Ручной запуск ───────────

async def _run_once() -> int:
    """Один прогон задач без Redis — для отладки и cron на сервере."""
    async with async_session_maker() as session:
        stats = await send_due_reminders(session)
        cleaned = await cleanup_stale_reminders(session)
    logger.info("Manual run finished: %s, cleaned=%s", stats, cleaned)
    await dispose_engine()
    return 0


def main() -> int:
    if "--run-once" in sys.argv:
        return asyncio.run(_run_once())

    if not settings.REDIS_ENABLED:
        logger.error(
            "Redis is disabled (REDIS_ENABLED=false): worker cannot start. "
            "Set REDIS_ENABLED=true or run with --run-once."
        )
        return 1

    from arq.worker import run_worker

    run_worker(WorkerSettings)  # type: ignore[arg-type]
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
