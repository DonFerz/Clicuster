"""Бизнес-логика записей клиентов (appointments).

ОБНОВЛЕНО 21.12.2026 (рефакторинг «один аккаунт + права»):
  • запись адресуется сотруднику-исполнителю (``staff_id``), а не ``master_id``;
  • права проверяются набором прав салона (``app/core/permissions.py``):
    ``appointments.manage`` — создавать/переносить/менять статус/удалять,
    ``appointments.view_all`` — видеть записи всей точки,
    ``appointments.mark_paid`` — отмечать оплату;
  • клиент может только отменить свою будущую запись и оставить комментарий.

Сохраняются прежние гарантии: проверка рабочего графика, защита от двойной
записи (блокировка строки + EXCLUDE в БД), серверный расчёт времени окончания.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.core.exceptions import (
    ConflictError,
    NotFoundError,
    PermissionDeniedError,
    ValidationError,
)
from app.core.permissions import (
    get_salon_permissions,
    get_view_all_salon_ids,
    has_permission,
    is_platform_admin,
)
from app.core.scheduling import ensure_bookable
from app.crud.appointment import (
    count_appointments,
    create_appointment,
    delete_appointment,
    get_appointment,
    has_overlapping_appointment,
    list_appointments,
    update_appointment,
)
from app.crud.salon import get_salon
from app.crud.service import get_service
from app.crud.staff import get_staff_with_services, lock_staff
from app.crud.user import get_user
from app.models.appointment import Appointment
from app.models.enums import Permission, RecordStatus, UserRole
from app.models.salon import Salon
from app.models.service import Service
from app.models.staff import SalonStaff
from app.models.user import User
from app.schemas.appointment import AppointmentCreate, AppointmentUpdate
from app.utils.timezone import to_utc, utcnow

# Разрешённые переходы. completed/cancelled/no_show — финальные.
_ALLOWED_TRANSITIONS: dict[RecordStatus, frozenset[RecordStatus]] = {
    RecordStatus.PENDING: frozenset(
        {
            RecordStatus.CONFIRMED,
            RecordStatus.CANCELLED,
            RecordStatus.COMPLETED,
            RecordStatus.NO_SHOW,
        }
    ),
    RecordStatus.CONFIRMED: frozenset(
        {
            RecordStatus.COMPLETED,
            RecordStatus.CANCELLED,
            RecordStatus.NO_SHOW,
        }
    ),
    RecordStatus.COMPLETED: frozenset(),
    RecordStatus.CANCELLED: frozenset(),
    RecordStatus.NO_SHOW: frozenset(),
}

_BOOKED_MESSAGE = "Staff member is already booked for this time"


# ─────────── Права ───────────

def is_admin(user: User) -> bool:
    """Администратор платформы."""
    return user.role == UserRole.ADMIN


async def ensure_can_access(
    database: AsyncSession,
    appointment: Appointment,
    user: User,
) -> set[str] | None:
    """Пускает клиента записи, её исполнителя и сотрудников с view_all.

    Возвращает набор прав в салоне (None для клиента без членства) —
    вызывающий код переиспользует его для проверки действий.
    """
    if is_platform_admin(user):
        return None
    if appointment.client_id == user.id:
        return None

    staff = appointment.staff
    if staff.user_id == user.id:
        return None

    perms = await get_salon_permissions(database, user, staff.salon_id)
    if has_permission(perms, Permission.APPOINTMENTS_VIEW_ALL):
        return perms

    raise PermissionDeniedError("You have no access to this appointment")


async def _permissions_or_empty(
    database: AsyncSession,
    user: User,
    salon_id: int,
) -> set[str]:
    perms = await get_salon_permissions(database, user, salon_id)
    return perms or set()


# ─────────── Проверки ───────────

async def _resolve_targets(
    database: AsyncSession,
    staff_id: int,
    service_id: int,
) -> tuple[SalonStaff, Salon, Service]:
    """Достаёт сотрудника, салон и услугу и проверяет их согласованность."""
    staff = await get_staff_with_services(database, staff_id)
    if staff is None:
        raise NotFoundError.by_id("Staff", staff_id)

    salon = await get_salon(database, staff.salon_id)
    if salon is None:
        raise NotFoundError.by_id("Salon", staff.salon_id)

    service = await get_service(database, service_id)
    if service is None:
        raise NotFoundError.by_id("Service", service_id)

    if service.salon_id != staff.salon_id:
        raise ValidationError(
            "Service belongs to another salon",
            fields={"service_id": "service is not provided in the staff's salon"},
        )
    if not salon.is_active:
        raise ConflictError("Salon is not active")
    if not staff.is_active:
        raise ConflictError("Staff member is not active")
    if not service.is_active:
        raise ConflictError("Service is not active")
    if all(item.id != service.id for item in staff.services):
        raise ValidationError(
            "Staff member does not provide this service",
            fields={"service_id": "staff is not linked to this service"},
        )

    return staff, salon, service


def _validate_start_time(start_time) -> None:
    """Проверяет, что время записи в допустимом окне."""
    now = utcnow()
    earliest = now + timedelta(minutes=settings.BOOKING_MIN_LEAD_MINUTES)
    latest = now + timedelta(days=settings.BOOKING_HORIZON_DAYS)

    if start_time < earliest:
        raise ValidationError(
            "start_time must be in the future",
            fields={"start_time": "time has already passed"},
        )
    if start_time > latest:
        raise ValidationError(
            "start_time is too far in the future",
            fields={
                "start_time": f"booking horizon is {settings.BOOKING_HORIZON_DAYS} days"
            },
        )


def _validate_transition(
    current: RecordStatus,
    new: RecordStatus,
) -> None:
    if new == current:
        return
    if new not in _ALLOWED_TRANSITIONS.get(current, frozenset()):
        raise ConflictError(
            f"Cannot change status from '{current.value}' to '{new.value}'"
        )


# ─────────── Создание ───────────

async def create_booking(
    database: AsyncSession,
    user: User,
    data: AppointmentCreate,
) -> Appointment:
    """Создаёт запись.

    Текущий пользователь по умолчанию становится клиентом. Записать другого
    клиента может сотрудник с правом ``appointments.manage``.
    """
    staff, salon, service = await _resolve_targets(
        database, data.staff_id, data.service_id
    )

    client_id = data.client_id if data.client_id is not None else user.id
    if client_id != user.id:
        perms = await _permissions_or_empty(database, user, salon.id)
        if not has_permission(perms, Permission.APPOINTMENTS_MANAGE):
            raise PermissionDeniedError(
                "Only staff with appointments.manage can create an "
                "appointment for another client"
            )
        client = await get_user(database, client_id)
        if client is None:
            raise NotFoundError.by_id("User", client_id)
        if not client.is_active:
            raise ConflictError("Client account is inactive")

    start_time = to_utc(data.start_time)
    _validate_start_time(start_time)
    end_time = start_time + timedelta(minutes=service.duration_minutes)

    await ensure_bookable(
        database,
        staff=staff,
        salon=salon,
        start_time=start_time,
        end_time=end_time,
    )

    # Блокируем сотрудника: параллельная заявка не пройдёт между проверкой
    # пересечения и INSERT.
    locked = await lock_staff(database, staff.id)
    if locked is None:
        raise NotFoundError.by_id("Staff", staff.id)
    if not locked.is_active:
        raise ConflictError("Staff member is not active")

    if await has_overlapping_appointment(
        database,
        staff_id=staff.id,
        start_time=start_time,
        end_time=end_time,
    ):
        raise ConflictError(_BOOKED_MESSAGE)

    try:
        return await create_appointment(
            database,
            client_id=client_id,
            staff_id=staff.id,
            service_id=service.id,
            start_time=start_time,
            end_time=end_time,
            comment=data.comment,
        )
    except IntegrityError:
        # Сработало EXCLUDE-ограничение в БД (гонка между процессами).
        raise ConflictError(_BOOKED_MESSAGE) from None


# ─────────── Изменение ───────────

async def update_booking(
    database: AsyncSession,
    user: User,
    appointment: Appointment,
    data: AppointmentUpdate,
) -> Appointment:
    """Перенос/смена статуса/комментарий/оплата с проверкой прав."""
    perms = await ensure_can_access(database, appointment, user)

    admin = is_platform_admin(user)
    client_of = appointment.client_id == user.id

    can_manage = admin or has_permission(perms, Permission.APPOINTMENTS_MANAGE)
    can_mark_paid = admin or has_permission(
        perms, Permission.APPOINTMENTS_MARK_PAID
    )

    values: dict[str, Any] = {}
    now = utcnow()

    if data.status is not None:
        _validate_transition(appointment.status, data.status)
        if client_of and not can_manage:
            # Клиент может только отменить свою будущую запись.
            if data.status != RecordStatus.CANCELLED:
                raise PermissionDeniedError(
                    "Clients can only cancel appointments"
                )
            if appointment.start_time <= now:
                raise ValidationError(
                    "Cannot cancel an appointment that has already started"
                )
        elif not can_manage:
            raise PermissionDeniedError(
                "Missing permission: appointments.manage"
            )
        values["status"] = data.status

    if data.is_paid is not None:
        if not can_mark_paid:
            raise PermissionDeniedError(
                "Missing permission: appointments.mark_paid"
            )
        values["is_paid"] = data.is_paid

    if data.start_time is not None:
        if not can_manage:
            raise PermissionDeniedError(
                "Missing permission: appointments.manage"
            )
        if appointment.status not in (
            RecordStatus.PENDING,
            RecordStatus.CONFIRMED,
        ):
            raise ConflictError(
                "Cannot reschedule a completed or cancelled appointment"
            )
        start_time = to_utc(data.start_time)
        _validate_start_time(start_time)
        end_time = start_time + timedelta(
            minutes=appointment.service.duration_minutes
        )

        await ensure_bookable(
            database,
            staff=appointment.staff,
            salon=appointment.staff.salon,
            start_time=start_time,
            end_time=end_time,
        )

        locked = await lock_staff(database, appointment.staff_id)
        if locked is None:
            raise NotFoundError.by_id("Staff", appointment.staff_id)
        if not locked.is_active:
            raise ConflictError("Staff member is not active")

        if await has_overlapping_appointment(
            database,
            staff_id=appointment.staff_id,
            start_time=start_time,
            end_time=end_time,
            exclude_id=appointment.id,
        ):
            raise ConflictError(_BOOKED_MESSAGE)

        values["start_time"] = start_time
        values["end_time"] = end_time

    if "comment" in data.model_fields_set:
        # Комментарий может править любой, у кого есть доступ к записи
        # (клиент, исполнитель, менеджер).
        values["comment"] = data.comment

    if not values:
        return appointment

    try:
        return await update_appointment(database, appointment, values)
    except IntegrityError:
        raise ConflictError(_BOOKED_MESSAGE) from None


# ─────────── Удаление ───────────

async def delete_booking(
    database: AsyncSession,
    user: User,
    appointment: Appointment,
) -> None:
    """Безвозвратное удаление записи (право ``appointments.manage``)."""
    perms = await ensure_can_access(database, appointment, user)
    if not (
        is_platform_admin(user)
        or has_permission(perms, Permission.APPOINTMENTS_MANAGE)
    ):
        raise PermissionDeniedError(
            "Missing permission: appointments.manage"
        )
    await delete_appointment(database, appointment)


# ─────────── Чтение ───────────

async def get_booking_or_404(
    database: AsyncSession,
    user: User,
    appointment_id: int,
) -> Appointment:
    """Достаёт запись и проверяет, что пользователю можно её видеть."""
    appointment = await get_appointment(database, appointment_id)
    if appointment is None:
        raise NotFoundError.by_id("Appointment", appointment_id)
    await ensure_can_access(database, appointment, user)
    return appointment


async def _scope_args(
    database: AsyncSession,
    user: User,
) -> dict[str, Any]:
    """Общие аргументы области видимости для list/count."""
    return {
        "user_id": user.id,
        "include_all": is_platform_admin(user),
        "view_all_salon_ids": await get_view_all_salon_ids(database, user),
    }


async def list_visible_appointments(
    database: AsyncSession,
    user: User,
    *,
    skip: int,
    limit: int,
    client_id: int | None = None,
    staff_id: int | None = None,
    salon_id: int | None = None,
    status: RecordStatus | None = None,
    date_from=None,
    date_to=None,
) -> list[Appointment]:
    """Список записей, доступных пользователю."""
    appointments = await list_appointments(
        database,
        skip=skip,
        limit=limit,
        client_id=client_id,
        staff_id=staff_id,
        salon_id=salon_id,
        status=status,
        date_from=date_from,
        date_to=date_to,
        **(await _scope_args(database, user)),
    )
    return list(appointments)


async def count_visible_appointments(
    database: AsyncSession,
    user: User,
    *,
    client_id: int | None = None,
    staff_id: int | None = None,
    salon_id: int | None = None,
    status: RecordStatus | None = None,
    date_from=None,
    date_to=None,
) -> int:
    """Количество доступных пользователю записей."""
    return await count_appointments(
        database,
        client_id=client_id,
        staff_id=staff_id,
        salon_id=salon_id,
        status=status,
        date_from=date_from,
        date_to=date_to,
        **(await _scope_args(database, user)),
    )
