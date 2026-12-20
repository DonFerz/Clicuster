"""Аналитика заведения.

ДОБАВЛЕНО 20.12.2026 (Фаза 1 MVP): владельцу нужна сводка по точке.
Считаем по записям салона за период: количество по статусам, выручку,
уникальных и новых клиентов, загрузку мастеров.

Выручка — сумма цен услуг завершённых записей (``completed``), в копейках.
Оплата (``is_paid``) пока не влияет на выручку: платёжный модуль появится
позже, а завершённая запись уже означает оказанную услугу.
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone

from sqlalchemy import case, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.appointment import Appointment
from app.models.enums import RecordStatus
from app.models.salon import Salon
from app.models.service import Service
from app.models.staff import SalonStaff
from app.models.user import User
from app.schemas.analytics import AnalyticsSummary, StaffLoad


def _period_bounds(
    salon: Salon,
    date_from: date,
    date_to: date,
) -> tuple[datetime, datetime]:
    """Границы периода в UTC по часовому поясу салона.

    Клиент/владелец мыслит датами в поясе салона, а в БД всё в UTC:
    «1 декабря» для Москвы — это 30 ноября 21:00 UTC.
    """
    from zoneinfo import ZoneInfo

    try:
        tz = ZoneInfo(salon.timezone)
    except Exception:  # noqa: BLE001
        tz = ZoneInfo("UTC")

    start = datetime.combine(date_from, time.min, tzinfo=tz).astimezone(
        timezone.utc
    )
    end = datetime.combine(
        date_to + timedelta(days=1), time.min, tzinfo=tz
    ).astimezone(timezone.utc)
    return start, end


async def get_analytics_summary(
    database: AsyncSession,
    *,
    salon: Salon,
    date_from: date,
    date_to: date,
) -> AnalyticsSummary:
    """Сводка по салону за период (включительно)."""
    start, end = _period_bounds(salon, date_from, date_to)

    base_filters = (
        SalonStaff.salon_id == salon.id,
        Appointment.start_time >= start,
        Appointment.start_time < end,
    )

    # ── Количество по статусам ──
    status_rows = await database.execute(
        select(Appointment.status, func.count())
        .select_from(Appointment)
        .join(SalonStaff, SalonStaff.id == Appointment.staff_id)
        .where(*base_filters)
        .group_by(Appointment.status)
    )
    by_status: dict[RecordStatus, int] = {
        status: int(count) for status, count in status_rows.all()
    }
    total = sum(by_status.values())

    # ── Выручка: сумма цен услуг завершённых записей ──
    revenue = int(
        (
            await database.execute(
                select(func.coalesce(func.sum(Service.price), 0))
                .select_from(Appointment)
                .join(SalonStaff, SalonStaff.id == Appointment.staff_id)
                .join(Service, Service.id == Appointment.service_id)
                .where(
                    *base_filters,
                    Appointment.status == RecordStatus.COMPLETED,
                )
            )
        ).scalar_one()
    )

    # ── Уникальные клиенты за период ──
    unique_clients = int(
        (
            await database.execute(
                select(func.count(func.distinct(Appointment.client_id)))
                .select_from(Appointment)
                .join(SalonStaff, SalonStaff.id == Appointment.staff_id)
                .where(*base_filters)
            )
        ).scalar_one()
    )

    # ── Новые клиенты: первый визит в этот салон попал в период ──
    first_visit = (
        select(
            Appointment.client_id.label("client_id"),
            func.min(Appointment.start_time).label("first_at"),
        )
        .join(SalonStaff, SalonStaff.id == Appointment.staff_id)
        .where(SalonStaff.salon_id == salon.id)
        .group_by(Appointment.client_id)
        .subquery()
    )
    new_clients = int(
        (
            await database.execute(
                select(func.count())
                .select_from(first_visit)
                .where(
                    first_visit.c.first_at >= start,
                    first_visit.c.first_at < end,
                )
            )
        ).scalar_one()
    )

    # ── Загрузка по мастерам ──
    load_rows = await database.execute(
        select(
            SalonStaff.id,
            User.full_name,
            func.count(Appointment.id),
            func.coalesce(
                func.sum(
                    case(
                        (
                            Appointment.status == RecordStatus.COMPLETED,
                            Service.price,
                        ),
                        else_=0,
                    )
                ),
                0,
            ),
        )
        .select_from(SalonStaff)
        .join(User, User.id == SalonStaff.user_id)
        .outerjoin(
            Appointment,
            (Appointment.staff_id == SalonStaff.id)
            & (Appointment.start_time >= start)
            & (Appointment.start_time < end),
        )
        .outerjoin(Service, Service.id == Appointment.service_id)
        .where(SalonStaff.salon_id == salon.id)
        .group_by(SalonStaff.id, User.full_name)
        .order_by(SalonStaff.id)
    )

    load_by_staff = [
        StaffLoad(
            staff_id=staff_id,
            staff_name=name,
            appointments=int(appointments),
            revenue=int(revenue_value),
        )
        for staff_id, name, appointments, revenue_value in load_rows.all()
    ]

    return AnalyticsSummary(
        salon_id=salon.id,
        date_from=date_from,
        date_to=date_to,
        appointments_total=total,
        pending=by_status.get(RecordStatus.PENDING, 0),
        confirmed=by_status.get(RecordStatus.CONFIRMED, 0),
        completed=by_status.get(RecordStatus.COMPLETED, 0),
        cancelled=by_status.get(RecordStatus.CANCELLED, 0),
        no_show=by_status.get(RecordStatus.NO_SHOW, 0),
        revenue=revenue,
        unique_clients=unique_clients,
        new_clients=new_clients,
        load_by_staff=load_by_staff,
    )


__all__ = ["get_analytics_summary"]
