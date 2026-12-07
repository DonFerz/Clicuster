"""Фоновые задачи: напоминания клиентам и мастерам.

ДОБАВЛЕНО 26.11.2026 (доведение до MVP): файл был заглушкой из одной строки,
напоминания отсутствовали.

Задачи рассчитаны на ARQ (Redis), но каждая функция — обычная async-функция
без побочных зависимостей от воркера: её можно вызвать и напрямую из тестов
или из cron/CLI.

Ключевая идея напоминаний: у записи есть appointments.reminder_sent_at.
Выбираются только записи, где он IS NULL и до начала осталось не больше
REMINDER_HOURS_BEFORE. Поэтому повторный запуск задачи не приводит к
повторным письмам, а отметка ставится только после успешной отправки хотя бы
в один канал.
"""

from __future__ import annotations

import logging
from datetime import timedelta

from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.crud.appointment import (
    list_appointments_due_for_reminder,
    mark_reminder_sent,
)
from app.models.appointment import Appointment
from app.utils.email import send_email
from app.utils.telegram import send_telegram_message
from app.utils.timezone import utcnow

logger = logging.getLogger(__name__)


def build_reminder_text(
    appointment: Appointment,
    *,
    salon_timezone: str,
) -> tuple[str, str]:
    """Формирует тему и текст напоминания.

    Время показываем в часовом поясе салона — клиенту бесполезно «11:00 UTC».
    """
    from zoneinfo import ZoneInfo

    try:
        tz = ZoneInfo(salon_timezone)
    except Exception:  # noqa: BLE001
        tz = ZoneInfo("UTC")

    local_start = appointment.start_time.astimezone(tz)
    when = local_start.strftime("%d.%m.%Y %H:%M")

    salon_name = appointment.master.salon.name
    master_name = appointment.master.user.full_name
    service_name = appointment.service.name

    subject = f"Напоминание о записи: {when}"
    body = (
        f"Здравствуйте, {appointment.client.full_name}!\n\n"
        f"Напоминаем о вашей записи:\n"
        f"  Салон: {salon_name}\n"
        f"  Мастер: {master_name}\n"
        f"  Услуга: {service_name}\n"
        f"  Когда: {when} ({salon_timezone})\n\n"
        f"Если планы изменились — отмените запись в личном кабинете.\n"
    )
    return subject, body


async def send_due_reminders(
    database: AsyncSession,
    *,
    now=None,
) -> dict[str, int]:
    """Отправляет напоминания по всем назревшим записям.

    Возвращает статистику: сколько найдено, отправлено и пропущено.
    Вызывается воркером по расписанию (раз в 10–15 минут).
    """
    now = now or utcnow()
    window_end = now + timedelta(hours=settings.REMINDER_HOURS_BEFORE)

    appointments = await list_appointments_due_for_reminder(
        database,
        now=now,
        window_end=window_end,
        limit=settings.REMINDER_BATCH_SIZE,
    )

    stats = {"candidates": len(appointments), "sent": 0, "skipped": 0}

    for appointment in appointments:
        salon_tz = appointment.master.salon.timezone
        subject, body = build_reminder_text(
            appointment, salon_timezone=salon_tz
        )

        delivered = False

        email_result = await send_email(
            appointment.client.email, subject, body
        )
        if email_result.ok:
            delivered = True

        chat_id = getattr(appointment.client, "telegram_chat_id", None)
        if chat_id:
            if await send_telegram_message(chat_id, f"{subject}\n\n{body}"):
                delivered = True

        if not delivered:
            # Ни один канал не сработал — не ставим отметку, попробуем
            # в следующий запуск (например, SMTP временно недоступен).
            stats["skipped"] += 1
            logger.warning(
                "Reminder for appointment %s was not delivered",
                appointment.id,
            )
            continue

        await mark_reminder_sent(database, appointment, sent_at=now)
        stats["sent"] += 1

    logger.info(
        "Reminders job finished: candidates=%s sent=%s skipped=%s",
        stats["candidates"],
        stats["sent"],
        stats["skipped"],
    )
    return stats


async def cleanup_stale_reminders(
    database: AsyncSession,
    *,
    now=None,
) -> int:
    """Помечает прошедшие записи как «напоминание не требуется».

    ДОБАВЛЕНО 26.11.2026: без этого записи, созданные «на сегодня» после
    окна напоминания, навсегда оставались бы в выборке должников и
    замедляли job.
    """
    from sqlalchemy import update

    from app.models.appointment import Appointment

    now = now or utcnow()
    result = await database.execute(
        update(Appointment)
        .where(
            Appointment.reminder_sent_at.is_(None),
            Appointment.start_time <= now,
        )
        .values(reminder_sent_at=now)
        .returning(Appointment.id)
    )
    ids = result.scalars().all()
    await database.commit()

    if ids:
        logger.info("Marked %s past appointments as no reminder needed", len(ids))
    return len(ids)


__all__ = [
    "build_reminder_text",
    "cleanup_stale_reminders",
    "send_due_reminders",
]
