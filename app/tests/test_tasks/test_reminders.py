"""Тесты напоминаний.

ДОБАВЛЕНО 26.11.2026 (доведение до MVP): app/tasks/jobs.py был заглушкой.
Здесь проверяются выборка «кому пора напомнить», идемпотентность (повторный
запуск не отправляет письмо дважды) и пометка прошедших записей.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.crud.appointment import get_appointment
from app.tasks import jobs
from app.tests.utils import (
    attach_service,
    create_appointment,
    create_executor,
    create_salon,
    create_service,
    register,
)


@pytest.fixture
def sent_emails(monkeypatch) -> list[tuple[str, str]]:
    """Перехватывает отправку писем и запоминает, что «ушло»."""
    outbox: list[tuple[str, str]] = []

    async def fake_send_email(to, subject, body, *, html=None):
        outbox.append((to, subject))

        class _Result:
            ok = True

        return _Result()

    monkeypatch.setattr(jobs, "send_email", fake_send_email)
    return outbox


async def _create_booking_at(client: AsyncClient, hours_ahead: int):
    owner = await register(client)
    salon = await create_salon(client, owner["headers"])
    service = await create_service(
        client, owner["headers"], salon["id"], duration_minutes=60
    )
    master = await create_executor(client, owner["headers"], salon["id"])
    await attach_service(client, owner["headers"], master["id"], service["id"])

    # Мастер работает круглосуточно: тест про напоминания, а не про график,
    # а «сейчас + N часов» может попасть на любое время суток.
    schedule = {
        "items": [
            {
                "weekday": weekday,
                "start_time": "00:00:00",
                "end_time": "23:59:00",
            }
            for weekday in range(7)
        ]
    }
    updated = await client.put(
        f"/api/v1/masters/{master['id']}/schedule",
        headers=owner["headers"],
        json=schedule,
    )
    assert updated.status_code == 200, updated.text

    client_user = await register(client)
    start = (datetime.now(timezone.utc) + timedelta(hours=hours_ahead)).replace(
        minute=0, second=0, microsecond=0
    )

    # Запись не может переходить через полночь (такое правило в
    # ensure_bookable), поэтому поздние часы сдвигаем на полдень следующего
    # дня — тест проверяет напоминания, а не границу суток.
    local = start.astimezone(ZoneInfo("Europe/Moscow"))
    if local.hour >= 22:
        local = (local + timedelta(days=1)).replace(hour=12, minute=0)
        start = local.astimezone(timezone.utc)

    appointment = await create_appointment(
        client,
        client_user["headers"],
        staff_id=master["id"],
        service_id=service["id"],
        start_time=start,
    )
    return appointment, client_user, start


async def test_reminder_is_sent_once(
    client: AsyncClient,
    db_session: AsyncSession,
    sent_emails: list[tuple[str, str]],
) -> None:
    appointment, user, _start = await _create_booking_at(client, hours_ahead=5)

    stats = await jobs.send_due_reminders(db_session)
    assert stats["sent"] == 1
    assert len(sent_emails) == 1
    assert sent_emails[0][0] == user["payload"]["email"]

    stored = await get_appointment(db_session, appointment["id"])
    assert stored is not None
    assert stored.reminder_sent_at is not None

    # повторный запуск ничего не отправляет
    again = await jobs.send_due_reminders(db_session)
    assert again["candidates"] == 0
    assert len(sent_emails) == 1


async def test_far_future_appointment_not_reminded(
    client: AsyncClient,
    db_session: AsyncSession,
    sent_emails: list[tuple[str, str]],
) -> None:
    await _create_booking_at(
        client, hours_ahead=settings.REMINDER_HOURS_BEFORE + 48
    )

    stats = await jobs.send_due_reminders(db_session)
    assert stats["candidates"] == 0
    assert sent_emails == []


async def test_cancelled_appointment_not_reminded(
    client: AsyncClient,
    db_session: AsyncSession,
    sent_emails: list[tuple[str, str]],
) -> None:
    appointment, user, _start = await _create_booking_at(client, hours_ahead=3)

    cancelled = await client.patch(
        f"/api/v1/appointments/{appointment['id']}",
        headers=user["headers"],
        json={"status": "cancelled"},
    )
    assert cancelled.status_code == 200

    stats = await jobs.send_due_reminders(db_session)
    assert stats["candidates"] == 0
    assert sent_emails == []


async def test_reminder_marked_unsent_when_delivery_fails(
    client: AsyncClient,
    db_session: AsyncSession,
    monkeypatch,
) -> None:
    appointment, _user, _start = await _create_booking_at(client, hours_ahead=3)

    async def failing_send_email(to, subject, body, *, html=None):
        class _Result:
            ok = False

        return _Result()

    monkeypatch.setattr(jobs, "send_email", failing_send_email)

    stats = await jobs.send_due_reminders(db_session)
    assert stats["sent"] == 0
    assert stats["skipped"] == 1

    stored = await get_appointment(db_session, appointment["id"])
    assert stored is not None
    assert stored.reminder_sent_at is None


async def test_cleanup_marks_past_appointments(
    db_session: AsyncSession,
    client: AsyncClient,
    sent_emails: list[tuple[str, str]],
) -> None:
    appointment, _user, start = await _create_booking_at(client, hours_ahead=5)

    cleaned = await jobs.cleanup_stale_reminders(
        db_session, now=start + timedelta(hours=1)
    )
    assert cleaned >= 1

    stored = await get_appointment(db_session, appointment["id"])
    assert stored is not None
    assert stored.reminder_sent_at is not None

    # после пометки напоминание уже не отправляется
    stats = await jobs.send_due_reminders(db_session)
    assert stats["candidates"] == 0


def test_reminder_text_uses_salon_timezone() -> None:
    """Текст напоминания показывает местное время салона, а не UTC."""
    from typing import Any, cast

    from app.tasks.jobs import build_reminder_text

    class _User:
        full_name = "Иван"
        email = "ivan@example.com"

    class _Salon:
        name = "Салон"
        timezone = "Europe/Moscow"

    class _Master:
        user = _User()
        salon = _Salon()

    class _Service:
        name = "Стрижка"

    class _Appointment:
        start_time = datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc)
        client = _User()
        staff = _Master()
        service = _Service()

    subject, body = build_reminder_text(
        cast(Any, _Appointment()), salon_timezone="Europe/Moscow"
    )
    assert "01.12.2026 12:00" in subject
    assert "01.12.2026 12:00" in body
    assert "Стрижка" in body
