"""HTTP-роутер кабинета сотрудника.

ДОБАВЛЕНО 20.12.2026 (Фаза 1 MVP): интерфейс сотрудника заведения.

Эндпоинты:
  GET    /staff/salons                      — мои рабочие точки;
  GET    /staff?salon_id=                   — сотрудники точки;
  POST   /staff                             — добавить сотрудника;
  PATCH  /staff/{staff_id}                  — роль/блокировка;
  DELETE /staff/{staff_id}                  — убрать сотрудника;
  GET    /staff/salon/{salon_id}/clients    — клиенты точки;
  GET    /staff/salon/{salon_id}/schedule   — данные сетки расписания;
  GET    /staff/salon/{salon_id}/analytics  — сводка (только владелец).

Права:
  * owner  — всё, включая персонал и аналитику;
  * admin  — расписание, клиенты, записи всех мастеров, услуги;
  * master — только свои записи и свои клиенты.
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
    can_manage_staff,
    can_view_analytics,
    get_salon_role,
    require_salon_role,
)
from app.crud.appointment import list_appointments
from app.crud.master import get_master_by_user_id
from app.crud.salon import get_salon
from app.crud.staff import (
    create_membership,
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
from app.models.enums import StaffPosition, UserRole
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

    Используется экраном выбора рабочей точки после входа. Платформенный
    админ видит все салоны (позиция owner).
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
            position=membership.position,
            is_active=membership.is_active,
        )
        for membership in memberships
    ]

    # Платформенный админ: показываем все активные салоны.
    if current_user.role == UserRole.ADMIN and not result:
        from app.crud.salon import get_salons

        salons = await get_salons(db, limit=100, is_active=True)
        result = [
            StaffSalonRead(
                salon_id=salon.id,
                salon_name=salon.name,
                address=salon.address,
                city_name=salon.city.name if salon.city else None,
                position=StaffPosition.OWNER,
                is_active=salon.is_active,
            )
            for salon in salons
        ]

    return result


# ─────────── Сотрудники точки ───────────

@router.get(
    "",
    response_model=list[StaffRead],
    summary="Сотрудники салона",
)
async def list_staff(
    db: DbSession,
    current_user: CurrentUser,
    salon_id: Annotated[int, Query(ge=1, description="Салон")],
    include_inactive: Annotated[bool, Query()] = False,
) -> list[SalonStaff]:
    """Список сотрудников точки с контактами.

    Доступно владельцу и администратору салона.
    """
    salon = await _get_salon_or_404(db, salon_id)
    await require_salon_role(
        db,
        current_user,
        salon,
        StaffPosition.OWNER,
        StaffPosition.ADMIN,
    )
    staff = await list_staff_by_salon(
        db, salon.id, active_only=not include_inactive
    )
    return list(staff)


@router.post(
    "",
    response_model=StaffRead,
    status_code=status.HTTP_201_CREATED,
    summary="Добавить сотрудника (владелец)",
)
async def create_staff(
    data: StaffCreate,
    db: DbSession,
    current_user: CurrentUser,
) -> SalonStaff:
    """Создаёт учётную запись и членство в салоне.

    * ``position=admin`` — администратор точки (без профиля мастера);
    * ``position=master`` — требует существующего профиля мастера в этом
      салоне (создаётся через ``POST /masters``);
    * ``position=owner`` — передача владения салоном: ``salons.owner_id``
      меняется, прежний владелец становится администратором.

    Доступно только владельцу салона (или платформенному админу).
    """
    salon = await _get_salon_or_404(db, data.salon_id)
    actor_role = await require_salon_role(
        db, current_user, salon, StaffPosition.OWNER
    )
    if not can_manage_staff(actor_role):
        raise PermissionDeniedError("Only salon owner can manage staff")

    # Мастер создаётся через POST /masters (там же профиль и график).
    # Здесь только выдаём членство уже существующему мастеру салона.
    if data.position == StaffPosition.MASTER:
        existing_user = await get_user_by_email(db, data.email)
        if existing_user is None:
            raise ConflictError(
                "Create the master via POST /masters first: "
                "position=master requires an existing master profile"
            )
        master = await get_master_by_user_id(db, existing_user.id)
        if master is None or master.salon_id != salon.id:
            raise ConflictError(
                "User has no master profile in this salon"
            )
        membership = await create_membership(
            db,
            user_id=existing_user.id,
            salon_id=salon.id,
            position=StaffPosition.MASTER,
        )
        created = await get_staff(db, membership.id)
        assert created is not None
        return created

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

    if data.position == StaffPosition.OWNER:
        # Передача владения: прежний владелец остаётся администратором.
        previous_owner_id = salon.owner_id
        salon.owner_id = user.id
        await db.commit()
        await create_membership(
            db,
            user_id=previous_owner_id,
            salon_id=salon.id,
            position=StaffPosition.ADMIN,
        )

    membership = await create_membership(
        db,
        user_id=user.id,
        salon_id=salon.id,
        position=data.position,
    )
    logger.info(
        "Staff created: staff_id=%s user_id=%s salon_id=%s position=%s by=%s",
        membership.id,
        user.id,
        salon.id,
        data.position.value,
        current_user.id,
    )
    created = await get_staff(db, membership.id)
    assert created is not None
    return created


@router.patch(
    "/{staff_id}",
    response_model=StaffRead,
    summary="Изменить роль или заблокировать сотрудника (владелец)",
)
async def update_staff(
    staff_id: StaffId,
    data: StaffUpdate,
    db: DbSession,
    current_user: CurrentUser,
) -> SalonStaff:
    """Меняет позицию или активность сотрудника.

    Нельзя понизить владельца салона (передача владения — отдельный
    сценарий через создание сотрудника с position=owner).
    """
    staff = await get_staff(db, staff_id)
    if staff is None:
        raise NotFoundError.by_id("Staff", staff_id)

    salon = await _get_salon_or_404(db, staff.salon_id)
    actor_role = await require_salon_role(
        db, current_user, salon, StaffPosition.OWNER
    )
    if not can_manage_staff(actor_role):
        raise PermissionDeniedError("Only salon owner can manage staff")

    if staff.position == StaffPosition.OWNER and (
        data.position is not None and data.position != StaffPosition.OWNER
    ):
        raise ConflictError(
            "Cannot demote the salon owner. Transfer ownership instead."
        )

    if staff.user_id == current_user.id and data.is_active is False:
        raise PermissionDeniedError("Cannot deactivate yourself")

    updated = await update_staff_crud(db, staff, data)
    logger.info(
        "Staff updated: staff_id=%s by=%s", staff_id, current_user.id
    )
    return updated


@router.delete(
    "/{staff_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    # response_model=None обязателен: из-за `from __future__ import
    # annotations` аннотация `-> None` превращается в строку, и FastAPI
    # пытается построить модель ответа для 204 (AssertionError).
    response_model=None,
    summary="Убрать сотрудника (владелец)",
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
    actor_role = await require_salon_role(
        db, current_user, salon, StaffPosition.OWNER
    )
    if not can_manage_staff(actor_role):
        raise PermissionDeniedError("Only salon owner can manage staff")

    if staff.position == StaffPosition.OWNER:
        raise ConflictError("Cannot remove the salon owner")

    await delete_staff_crud(db, staff)
    logger.info("Staff removed: staff_id=%s by=%s", staff_id, current_user.id)


# ─────────── Клиенты точки ───────────

@router.get(
    "/salon/{salon_id}/clients",
    response_model=list[SalonClientRead],
    summary="Клиенты салона",
)
async def salon_clients(
    salon_id: SalonId,
    db: DbSession,
    current_user: CurrentUser,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> list[SalonClientRead]:
    """Клиенты, которые записывались в салон.

    Владелец и администратор видят всех клиентов точки; мастер — только
    своих (по своим записям).
    """
    salon = await _get_salon_or_404(db, salon_id)
    role = await require_salon_role(
        db,
        current_user,
        salon,
        StaffPosition.OWNER,
        StaffPosition.ADMIN,
        StaffPosition.MASTER,
    )

    master_id: int | None = None
    if role == StaffPosition.MASTER:
        master = await get_master_by_user_id(db, current_user.id)
        if master is None or master.salon_id != salon.id:
            return []
        master_id = master.id

    return await list_salon_clients(
        db, salon.id, master_id=master_id, limit=limit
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
    master_id: Annotated[
        int | None, Query(ge=1, description="Фильтр по мастеру")
    ] = None,
) -> list:
    """Записи салона за день — данные для сетки сотрудника.

    Владелец и администратор получают все записи всех мастеров; мастер —
    только свои (даже если передаст чужой ``master_id``).
    """
    salon = await _get_salon_or_404(db, salon_id)
    role = await require_salon_role(
        db,
        current_user,
        salon,
        StaffPosition.OWNER,
        StaffPosition.ADMIN,
        StaffPosition.MASTER,
    )

    try:
        tz = ZoneInfo(salon.timezone)
    except Exception:  # noqa: BLE001
        tz = ZoneInfo("UTC")

    target_day = day or datetime.now(tz).date()
    start = datetime.combine(target_day, time.min, tzinfo=tz).astimezone(
        timezone.utc
    )
    end = start + timedelta(days=1)

    if role == StaffPosition.MASTER:
        master = await get_master_by_user_id(db, current_user.id)
        if master is None or master.salon_id != salon.id:
            return []
        master_id = master.id

    appointments = await list_appointments(
        db,
        skip=0,
        limit=500,
        user_id=current_user.id,
        include_all=True,
        salon_id=salon.id,
        master_id=master_id,
        date_from=start,
        date_to=end,
    )
    return list(appointments)


# ─────────── Аналитика ───────────

@router.get(
    "/salon/{salon_id}/analytics",
    response_model=AnalyticsSummary,
    summary="Аналитика салона (только владелец)",
)
async def salon_analytics(
    salon_id: SalonId,
    db: DbSession,
    current_user: CurrentUser,
    date_from: Annotated[date | None, Query()] = None,
    date_to: Annotated[date | None, Query()] = None,
) -> AnalyticsSummary:
    """Сводка по точке за период (по умолчанию — текущий месяц).

    Доступно только владельцу салона (и платформенному админу).
    """
    salon = await _get_salon_or_404(db, salon_id)
    role = await get_salon_role(db, current_user, salon)
    if not can_view_analytics(role):
        raise PermissionDeniedError(
            "Only salon owner can view analytics"
        )

    try:
        tz = ZoneInfo(salon.timezone)
    except Exception:  # noqa: BLE001
        tz = ZoneInfo("UTC")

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
