"""HTTP-роутер кабинета сотрудника.

ОБНОВЛЕНО 21.12.2026 (рефакторинг «один аккаунт + права»):
  • сотрудник — одна учётная запись ``staff`` с набором прав
    (``salon_staff.permissions``);
  • владелец выдаёт и забирает права через ``PATCH /staff/{id}``;
  • права проверяются через ``require_permission``:
    ``staff.manage`` — персонал, ``clients.view`` — клиенты,
    ``appointments.view_all`` — записи всей точки,
    ``analytics.view`` — аналитика.

Эндпоинты:
  GET    /staff/salons                      — мои рабочие точки;
  GET    /staff?salon_id=                   — сотрудники точки;
  POST   /staff                             — добавить сотрудника;
  PATCH  /staff/{id}                        — права/блокировка;
  DELETE /staff/{id}                        — убрать сотрудника;
  GET    /staff/salon/{id}/clients          — клиенты точки;
  GET    /staff/salon/{id}/schedule         — сетка расписания на день;
  GET    /staff/salon/{id}/analytics        — сводка (analytics.view).
"""

from __future__ import annotations

import logging
from datetime import date, datetime, time, timedelta, timezone
from typing import Annotated
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Path, Query, status
from sqlalchemy.exc import IntegrityError

from app.core.analytics import get_analytics_summary
from app.core.exceptions import (
    ConflictError,
    NotFoundError,
    PermissionDeniedError,
    ValidationError,
)
from app.core.permissions import (
    get_salon_permissions,
    has_permission,
    require_permission,
)
from app.crud.appointment import list_appointments
from app.crud.salon import get_salon, get_salons
from app.crud.staff import (
    create_membership,
    get_membership,
    get_staff,
    list_memberships_by_user,
    list_salon_clients,
    list_staff_by_salon,
)
from app.crud.staff import (
    delete_staff as delete_staff_crud,
)
from app.crud.staff import (
    update_staff as update_staff_crud,
)
from app.crud.user import create_user, get_user_by_email
from app.dependencies import CurrentUser, DbSession
from app.models.enums import ALL_PERMISSIONS, Permission, UserRole
from app.models.salon import Salon
from app.models.staff import SalonStaff
from app.schemas import (
    AnalyticsSummary,
    AppointmentRead,
    SalonClientRead,
    StaffCreate,
    StaffRead,
    StaffSalonRead,
    StaffUpdate,
)
from app.schemas.user import UserCreate

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/staff", tags=["staff"])

SalonId = Annotated[int, Path(ge=1, description="Идентификатор салона")]
StaffId = Annotated[int, Path(ge=1, description="Идентификатор сотрудника")]


async def _get_salon_or_404(db: DbSession, salon_id: int) -> Salon:
    salon = await get_salon(db, salon_id)
    if salon is None:
        raise NotFoundError.by_id("Salon", salon_id)
    return salon


def _salon_tz(salon: Salon) -> ZoneInfo:
    try:
        return ZoneInfo(salon.timezone)
    except Exception:  # noqa: BLE001
        return ZoneInfo("UTC")


# ─────────── Мои рабочие точки ───────────

@router.get(
    "/salons",
    response_model=list[StaffSalonRead],
    summary="Мои рабочие точки",
)
async def my_salons(
    db: DbSession,
    current_user: CurrentUser,
) -> list[StaffSalonRead]:
    """Салоны, где пользователь сотрудник.

    Экран выбора рабочей точки после входа. Платформенный админ видит
    все активные салоны.
    """
    memberships = await list_memberships_by_user(db, current_user.id)
    result = [
        StaffSalonRead(
            salon_id=membership.salon_id,
            salon_name=membership.salon.name,
            address=membership.salon.address,
            city_name=(
                membership.salon.city.name
                if membership.salon.city is not None
                else None
            ),
            permissions=sorted(set(membership.permissions)),
            is_owner=membership.salon.owner_id == current_user.id,
            is_active=membership.is_active,
        )
        for membership in memberships
    ]

    if current_user.role == UserRole.ADMIN and not result:
        salons = await get_salons(db, limit=100, is_active=True)
        result = [
            StaffSalonRead(
                salon_id=salon.id,
                salon_name=salon.name,
                address=salon.address,
                city_name=salon.city.name if salon.city else None,
                permissions=sorted(ALL_PERMISSIONS),
                is_owner=True,
                is_active=salon.is_active,
            )
            for salon in salons
        ]

    return result


# ─────────── Сотрудники точки ───────────

@router.get(
    "",
    response_model=list[StaffRead],
    summary="Сотрудники салона (staff.manage)",
)
async def list_staff(
    db: DbSession,
    current_user: CurrentUser,
    salon_id: Annotated[int, Query(ge=1, description="Салон")],
    include_inactive: Annotated[bool, Query()] = False,
) -> list[SalonStaff]:
    """Список сотрудников точки с контактами и наборами прав."""
    salon = await _get_salon_or_404(db, salon_id)
    await require_permission(db, current_user, salon, Permission.STAFF_MANAGE)
    staff = await list_staff_by_salon(
        db, salon.id, active_only=not include_inactive
    )
    return list(staff)


@router.post(
    "",
    response_model=StaffRead,
    status_code=status.HTTP_201_CREATED,
    summary="Добавить сотрудника (staff.manage)",
)
async def create_staff(
    data: StaffCreate,
    db: DbSession,
    current_user: CurrentUser,
) -> SalonStaff:
    """Создаёт аккаунт сотрудника и членство с набором прав.

    ``template`` — предустановка (owner/admin/master), ``permissions`` —
    явный список (переопределяет шаблон). Владелец может сразу выдать
    любые права, а потом менять их через ``PATCH``.

    Исполнитель (мастер) создаётся через ``POST /masters``: у него есть
    услуги и график, и на него записываются клиенты.
    """
    salon = await _get_salon_or_404(db, data.salon_id)
    await require_permission(db, current_user, salon, Permission.STAFF_MANAGE)

    existing_user = await get_user_by_email(db, data.email)
    if existing_user is not None:
        raise ConflictError("User with this email already exists")

    try:
        user = await create_user(
            db,
            UserCreate(
                full_name=data.full_name,
                email=data.email,
                phone=data.phone,
                password=data.password,
            ),
            role=UserRole.STAFF,
        )
    except IntegrityError:
        raise ConflictError("User with this email already exists") from None

    membership = await create_membership(
        db,
        user_id=user.id,
        salon_id=salon.id,
        permissions=data.resolved_permissions(),
        description=data.description,
    )
    logger.info(
        "Staff created: staff_id=%s user_id=%s salon_id=%s by=%s",
        membership.id,
        user.id,
        salon.id,
        current_user.id,
    )
    created = await get_staff(db, membership.id)
    assert created is not None
    return created


@router.patch(
    "/{staff_id}",
    response_model=StaffRead,
    summary="Изменить права или заблокировать сотрудника (staff.manage)",
)
async def update_staff(
    staff_id: StaffId,
    data: StaffUpdate,
    db: DbSession,
    current_user: CurrentUser,
) -> SalonStaff:
    """Меняет набор прав, активность или описание.

    * владельца салона нельзя заблокировать — передайте владение;
    * нельзя заблокировать себя;
    * владелец всегда имеет полный набор прав (права его членства
      не влияют на доступ, запись хранится для единообразия).
    """
    staff = await get_staff(db, staff_id)
    if staff is None:
        raise NotFoundError.by_id("Staff", staff_id)

    salon = await _get_salon_or_404(db, staff.salon_id)
    await require_permission(db, current_user, salon, Permission.STAFF_MANAGE)

    if staff.user_id == salon.owner_id and data.is_active is False:
        raise ConflictError(
            "Cannot deactivate the salon owner. Transfer ownership instead."
        )
    if staff.user_id == current_user.id and data.is_active is False:
        raise PermissionDeniedError("Cannot deactivate yourself")

    updated = await update_staff_crud(db, staff, data)
    logger.info("Staff updated: staff_id=%s by=%s", staff_id, current_user.id)
    return updated


@router.delete(
    "/{staff_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_model=None,
    summary="Убрать сотрудника (staff.manage)",
)
async def delete_staff(
    staff_id: StaffId,
    db: DbSession,
    current_user: CurrentUser,
) -> None:
    """Удаляет членство. Учётная запись пользователя остаётся."""
    staff = await get_staff(db, staff_id)
    if staff is None:
        raise NotFoundError.by_id("Staff", staff_id)

    salon = await _get_salon_or_404(db, staff.salon_id)
    await require_permission(db, current_user, salon, Permission.STAFF_MANAGE)

    if staff.user_id == salon.owner_id:
        raise ConflictError("Cannot remove the salon owner")

    await delete_staff_crud(db, staff)
    logger.info("Staff removed: staff_id=%s by=%s", staff_id, current_user.id)


# ─────────── Клиенты точки ───────────

@router.get(
    "/salon/{salon_id}/clients",
    response_model=list[SalonClientRead],
    summary="Клиенты салона (clients.view)",
)
async def salon_clients(
    salon_id: SalonId,
    db: DbSession,
    current_user: CurrentUser,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> list[SalonClientRead]:
    """Клиенты, которые записывались в салон.

    С правом ``appointments.view_all`` — все клиенты точки; без него —
    только клиенты самого сотрудника.
    """
    salon = await _get_salon_or_404(db, salon_id)
    perms = await require_permission(
        db, current_user, salon, Permission.CLIENTS_VIEW
    )

    own_staff_id: int | None = None
    if not has_permission(perms, Permission.APPOINTMENTS_VIEW_ALL):
        membership = await get_membership(db, current_user.id, salon.id)
        own_staff_id = membership.id if membership else -1

    return await list_salon_clients(
        db, salon.id, staff_id=own_staff_id, limit=limit
    )


# ─────────── Сетка расписания ───────────

@router.get(
    "/salon/{salon_id}/schedule",
    response_model=list[AppointmentRead],
    summary="Записи салона на день (сетка расписания)",
)
async def salon_schedule(
    salon_id: SalonId,
    db: DbSession,
    current_user: CurrentUser,
    day: Annotated[
        date | None,
        Query(description="День в часовом поясе салона (по умолчанию сегодня)"),
    ] = None,
    staff_id: Annotated[
        int | None, Query(ge=1, description="Фильтр по исполнителю")
    ] = None,
) -> list:
    """Записи салона за день — данные для сетки сотрудника.

    С правом ``appointments.view_all`` — все записи всех исполнителей;
    без него — только свои (чужой ``staff_id`` игнорируется).
    """
    salon = await _get_salon_or_404(db, salon_id)
    perms = await get_salon_permissions(db, current_user, salon)
    if perms is None:
        raise PermissionDeniedError("You are not a staff member of this salon")

    tz = _salon_tz(salon)
    target_day = day or datetime.now(tz).date()
    start = datetime.combine(
        target_day, time.min, tzinfo=tz
    ).astimezone(timezone.utc)
    end = start + timedelta(days=1)

    include_all = has_permission(perms, Permission.APPOINTMENTS_VIEW_ALL)
    if not include_all:
        membership = await get_membership(db, current_user.id, salon.id)
        if membership is None:
            return []
        staff_id = membership.id

    appointments = await list_appointments(
        db,
        skip=0,
        limit=500,
        user_id=current_user.id,
        include_all=True,
        salon_id=salon.id,
        staff_id=staff_id,
        date_from=start,
        date_to=end,
    )
    return list(appointments)


# ─────────── Аналитика ───────────

@router.get(
    "/salon/{salon_id}/analytics",
    response_model=AnalyticsSummary,
    summary="Аналитика салона (analytics.view)",
)
async def salon_analytics(
    salon_id: SalonId,
    db: DbSession,
    current_user: CurrentUser,
    date_from: Annotated[date | None, Query()] = None,
    date_to: Annotated[date | None, Query()] = None,
) -> AnalyticsSummary:
    """Сводка по точке за период (по умолчанию — текущий месяц).

    Доступно сотрудникам с правом ``analytics.view`` (владелец и те, кому
    он его выдал).
    """
    salon = await _get_salon_or_404(db, salon_id)
    await require_permission(
        db, current_user, salon, Permission.ANALYTICS_VIEW
    )

    tz = _salon_tz(salon)
    today = datetime.now(tz).date()
    period_from = date_from or today.replace(day=1)
    period_to = date_to or today
    if period_to < period_from:
        raise ValidationError(
            "date_to must be on or after date_from",
            fields={"date_to": "invalid period"},
        )

    return await get_analytics_summary(
        db, salon=salon, date_from=period_from, date_to=period_to
    )


__all__ = ["router"]
