"""CRUD записей клиентов.

ОБНОВЛЕНО 21.12.2026 (рефакторинг «один аккаунт + права»):
  • ``master_id`` → ``staff_id`` (запись адресована сотруднику-исполнителю);
  • область видимости строится по правам: клиент — свои, сотрудник — свои
    записи, салоны с правом ``appointments.view_all`` — все записи точки,
    владелец салона — всё, админ платформы — всё.
"""

from collections.abc import Sequence
from datetime import datetime
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.exceptions import NotFoundError
from app.models.appointment import Appointment
from app.models.enums import RecordStatus
from app.models.salon import Salon
from app.models.staff import SalonStaff

# Цепочка eager-загрузки: у записи есть сотрудник (а у него — user и salon),
# клиент и услуга. Всё это нужно для AppointmentRead и проверки прав.
_APPOINTMENT_LOAD_OPTIONS = (
    selectinload(Appointment.staff).selectinload(SalonStaff.user),
    selectinload(Appointment.staff).selectinload(SalonStaff.salon),
    selectinload(Appointment.client),
    selectinload(Appointment.service),
)


async def _get_appointment_full(
    database: AsyncSession, appointment_id: int
) -> Appointment | None:
    """Загружает запись со всеми вложенными сущностями."""
    result = await database.execute(
        select(Appointment)
        .where(Appointment.id == appointment_id)
        .options(*_APPOINTMENT_LOAD_OPTIONS)
    )
    return result.scalar_one_or_none()


async def create_appointment(
    database: AsyncSession,
    *,
    client_id: int,
    staff_id: int,
    service_id: int,
    start_time: datetime,
    end_time: datetime,
    comment: str | None = None,
    status: RecordStatus = RecordStatus.PENDING,
) -> Appointment:
    """Создание записи.

    Вызывать только из app/core/appointments.py: там проверяются права,
    график, пересечения и удерживается блокировка сотрудника.
    """
    appointment = Appointment(
        client_id=client_id,
        staff_id=staff_id,
        service_id=service_id,
        start_time=start_time,
        end_time=end_time,
        status=status,
        comment=comment,
    )
    database.add(appointment)
    try:
        await database.commit()
    except Exception:
        await database.rollback()
        raise

    created = await _get_appointment_full(database, appointment.id)
    if created is None:
        raise NotFoundError.by_id("Appointment", appointment.id)
    return created


async def get_appointment(
    database: AsyncSession,
    appointment_id: int,
) -> Appointment | None:
    """Запись по id со всеми связями."""
    return await _get_appointment_full(database, appointment_id)


def _apply_scope(
    stmt,
    *,
    user_id: int | None,
    include_all: bool,
    view_all_salon_ids: Sequence[int] | None,
    salon_id: int | None,
    client_id: int | None,
    staff_id: int | None,
    status: RecordStatus | None,
    date_from: datetime | None,
    date_to: datetime | None,
):
    """Фильтрация и область видимости для list/count.

    ``include_all=True`` — администратор платформы (без ограничений).
    Иначе запись видна, если пользователь: её клиент, её исполнитель,
    владелец салона или сотрудник с правом ``appointments.view_all``
    в этом салоне (``view_all_salon_ids``).
    """
    stmt = stmt.join(SalonStaff, SalonStaff.id == Appointment.staff_id).join(
        Salon, Salon.id == SalonStaff.salon_id
    )

    if not include_all and user_id is not None:
        conditions = [
            Appointment.client_id == user_id,
            SalonStaff.user_id == user_id,
            Salon.owner_id == user_id,
        ]
        if view_all_salon_ids:
            conditions.append(SalonStaff.salon_id.in_(list(view_all_salon_ids)))
        stmt = stmt.where(or_(*conditions))

    if salon_id is not None:
        stmt = stmt.where(SalonStaff.salon_id == salon_id)
    if client_id is not None:
        stmt = stmt.where(Appointment.client_id == client_id)
    if staff_id is not None:
        stmt = stmt.where(Appointment.staff_id == staff_id)
    if status is not None:
        stmt = stmt.where(Appointment.status == status)
    if date_from is not None:
        stmt = stmt.where(Appointment.start_time >= date_from)
    if date_to is not None:
        stmt = stmt.where(Appointment.start_time <= date_to)
    return stmt


async def list_appointments(
    database: AsyncSession,
    *,
    skip: int = 0,
    limit: int = 20,
    user_id: int | None = None,
    include_all: bool = False,
    view_all_salon_ids: Sequence[int] | None = None,
    client_id: int | None = None,
    staff_id: int | None = None,
    salon_id: int | None = None,
    status: RecordStatus | None = None,
    date_from: datetime | None = None,
    date_to: datetime | None = None,
) -> Sequence[Appointment]:
    """Список записей под фильтром с пагинацией."""
    stmt = _apply_scope(
        select(Appointment).options(*_APPOINTMENT_LOAD_OPTIONS),
        user_id=user_id,
        include_all=include_all,
        view_all_salon_ids=view_all_salon_ids,
        salon_id=salon_id,
        client_id=client_id,
        staff_id=staff_id,
        status=status,
        date_from=date_from,
        date_to=date_to,
    )

    result = await database.execute(
        stmt.order_by(Appointment.start_time, Appointment.id)
        .offset(skip)
        .limit(limit)
    )

    return result.scalars().all()


async def count_appointments(
    database: AsyncSession,
    *,
    user_id: int | None = None,
    include_all: bool = False,
    view_all_salon_ids: Sequence[int] | None = None,
    client_id: int | None = None,
    staff_id: int | None = None,
    salon_id: int | None = None,
    status: RecordStatus | None = None,
    date_from: datetime | None = None,
    date_to: datetime | None = None,
) -> int:
    """Количество записей под фильтром."""
    stmt = _apply_scope(
        select(func.count()).select_from(Appointment),
        user_id=user_id,
        include_all=include_all,
        view_all_salon_ids=view_all_salon_ids,
        salon_id=salon_id,
        client_id=client_id,
        staff_id=staff_id,
        status=status,
        date_from=date_from,
        date_to=date_to,
    )
    return int((await database.execute(stmt)).scalar_one())


async def has_overlapping_appointment(
    database: AsyncSession,
    *,
    staff_id: int,
    start_time: datetime,
    end_time: datetime,
    exclude_id: int | None = None,
) -> bool:
    """Есть ли у сотрудника активная запись, пересекающаяся с интервалом.

    Интервалы полуоткрытые [start, end): «10:00–11:00» и «11:00–12:00»
    не конфликтуют. Отменённые записи не учитываются.
    """
    stmt = (
        select(func.count())
        .select_from(Appointment)
        .where(
            Appointment.staff_id == staff_id,
            Appointment.status != RecordStatus.CANCELLED,
            Appointment.start_time < end_time,
            Appointment.end_time > start_time,
        )
    )
    if exclude_id is not None:
        stmt = stmt.where(Appointment.id != exclude_id)
    return int((await database.execute(stmt)).scalar_one()) > 0


async def list_staff_appointments_between(
    database: AsyncSession,
    *,
    staff_id: int,
    start_time: datetime,
    end_time: datetime,
) -> Sequence[Appointment]:
    """Активные записи сотрудника, пересекающиеся с интервалом.

    Используется расчётом свободных окон: один запрос на весь диапазон.
    """
    result = await database.execute(
        select(Appointment)
        .where(
            Appointment.staff_id == staff_id,
            Appointment.status != RecordStatus.CANCELLED,
            Appointment.start_time < end_time,
            Appointment.end_time > start_time,
        )
        .order_by(Appointment.start_time)
    )
    return result.scalars().all()


async def list_appointments_due_for_reminder(
    database: AsyncSession,
    *,
    now: datetime,
    window_end: datetime,
    limit: int = 200,
) -> Sequence[Appointment]:
    """Записи, которым пора отправить напоминание.

    Выбираются только будущие активные записи в окне «за N часов до начала»,
    по которым напоминание ещё не отправлялось (``reminder_sent_at IS NULL``).
    """
    result = await database.execute(
        select(Appointment)
        .where(
            Appointment.reminder_sent_at.is_(None),
            Appointment.status.in_(
                (RecordStatus.PENDING, RecordStatus.CONFIRMED)
            ),
            Appointment.start_time > now,
            Appointment.start_time <= window_end,
        )
        .options(*_APPOINTMENT_LOAD_OPTIONS)
        .order_by(Appointment.start_time)
        .limit(limit)
    )
    return result.scalars().all()


async def mark_reminder_sent(
    database: AsyncSession,
    appointment: Appointment,
    *,
    sent_at: datetime,
) -> None:
    """Ставит отметку об отправленном напоминании."""
    appointment.reminder_sent_at = sent_at
    try:
        await database.commit()
    except Exception:
        await database.rollback()
        raise


async def update_appointment(
    database: AsyncSession,
    appointment: Appointment,
    values: dict[str, Any],
) -> Appointment:
    """Применяет проверенные бизнес-слоем значения и коммитит."""
    for field, value in values.items():
        setattr(appointment, field, value)

    appointment_id = appointment.id

    try:
        await database.commit()
    except Exception:
        await database.rollback()
        raise

    updated = await _get_appointment_full(database, appointment_id)
    if updated is None:
        raise NotFoundError.by_id("Appointment", appointment_id)
    return updated


async def delete_appointment(
    database: AsyncSession,
    appointment: Appointment,
) -> None:
    """Удаление записи."""
    try:
        await database.delete(appointment)
        await database.commit()
    except Exception:
        await database.rollback()
        raise
