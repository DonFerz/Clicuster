"""CRUD сотрудников салона: права, услуги, исполнители, клиенты.

ОБНОВЛЕНО 21.12.2026 (рефакторинг «один аккаунт + права»):
  • ``salon_staff`` — единственная сущность «человек ↔ салон»;
  • права хранятся в ``permissions`` (JSON-массив), а не в enum;
  • «исполнитель» — сотрудник с хотя бы одной услугой (см. ``is_executor``);
  • функции удалённого ``crud/master.py`` переехали сюда.
"""

from collections.abc import Sequence

from sqlalchemy import exists, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.security import hash_password
from app.models.appointment import Appointment
from app.models.enums import PERMISSION_TEMPLATES, RecordStatus, UserRole
from app.models.salon import Salon
from app.models.service import Service
from app.models.staff import SalonStaff, staff_services
from app.models.user import User
from app.schemas.master import MasterCreate, MasterUpdate
from app.schemas.staff import SalonClientRead, StaffUpdate

# ─────────── Членство ───────────

async def get_membership(
    database: AsyncSession,
    user_id: int,
    salon_id: int,
) -> SalonStaff | None:
    """Членство пользователя в конкретном салоне."""
    result = await database.execute(
        select(SalonStaff).where(
            SalonStaff.user_id == user_id,
            SalonStaff.salon_id == salon_id,
        )
    )
    return result.scalar_one_or_none()


async def list_memberships_by_user(
    database: AsyncSession,
    user_id: int,
    *,
    active_only: bool = True,
) -> Sequence[SalonStaff]:
    """Рабочие точки пользователя (для выбора после входа)."""
    stmt = (
        select(SalonStaff)
        .where(SalonStaff.user_id == user_id)
        .options(selectinload(SalonStaff.salon).selectinload(Salon.city))
        .order_by(SalonStaff.salon_id)
    )
    if active_only:
        stmt = stmt.where(SalonStaff.is_active.is_(True))
    result = await database.execute(stmt)
    return result.scalars().all()


async def list_staff_by_salon(
    database: AsyncSession,
    salon_id: int,
    *,
    active_only: bool = False,
) -> Sequence[SalonStaff]:
    """Все сотрудники салона с контактами."""
    stmt = (
        select(SalonStaff)
        .where(SalonStaff.salon_id == salon_id)
        .options(selectinload(SalonStaff.user))
        .order_by(SalonStaff.id)
    )
    if active_only:
        stmt = stmt.where(SalonStaff.is_active.is_(True))
    result = await database.execute(stmt)
    return result.scalars().all()


async def get_staff(database: AsyncSession, staff_id: int) -> SalonStaff | None:
    """Сотрудник по id с контактами."""
    result = await database.execute(
        select(SalonStaff)
        .where(SalonStaff.id == staff_id)
        .options(selectinload(SalonStaff.user))
    )
    return result.scalar_one_or_none()


async def get_staff_with_services(
    database: AsyncSession, staff_id: int
) -> SalonStaff | None:
    """Сотрудник с учётной записью и услугами (для бронирования)."""
    result = await database.execute(
        select(SalonStaff)
        .where(SalonStaff.id == staff_id)
        .options(
            selectinload(SalonStaff.user),
            selectinload(SalonStaff.services),
        )
    )
    return result.scalar_one_or_none()


async def get_staff_by_user_id(
    database: AsyncSession, user_id: int
) -> SalonStaff | None:
    """Первое членство пользователя (для «мой профиль сотрудника»)."""
    result = await database.execute(
        select(SalonStaff)
        .where(SalonStaff.user_id == user_id)
        .options(selectinload(SalonStaff.user))
        .order_by(SalonStaff.id)
        .limit(1)
    )
    return result.scalar_one_or_none()


async def lock_staff(
    database: AsyncSession, staff_id: int
) -> SalonStaff | None:
    """Блокирует строку сотрудника до конца транзакции.

    Защита от гонки при одновременной записи на одно время: та же роль,
    что раньше играл ``lock_master``.
    """
    result = await database.execute(
        select(SalonStaff).where(SalonStaff.id == staff_id).with_for_update()
    )
    return result.scalar_one_or_none()


async def create_membership(
    database: AsyncSession,
    *,
    user_id: int,
    salon_id: int,
    permissions: list[str],
    description: str | None = None,
    commit: bool = True,
) -> SalonStaff:
    """Создаёт членство. Повторный вызов обновляет права."""
    existing = await get_membership(database, user_id, salon_id)
    if existing is not None:
        existing.permissions = sorted(set(permissions))
        existing.is_active = True
        if description is not None:
            existing.description = description
        if commit:
            await database.commit()
            await database.refresh(existing)
        return existing

    membership = SalonStaff(
        user_id=user_id,
        salon_id=salon_id,
        permissions=sorted(set(permissions)),
        description=description,
        is_active=True,
    )
    database.add(membership)
    if commit:
        try:
            await database.commit()
        except Exception:
            await database.rollback()
            raise
        await database.refresh(membership)
    return membership


async def update_staff(
    database: AsyncSession,
    staff: SalonStaff,
    data: StaffUpdate | MasterUpdate,
) -> SalonStaff:
    """Обновляет права/активность/описание сотрудника.

    Принимает ``StaffUpdate`` (кабинет сотрудника) и ``MasterUpdate``
    (карточка исполнителя): наборы полей совместимы.
    """
    values = data.model_dump(exclude_unset=True)
    if "permissions" in values and values["permissions"] is not None:
        values["permissions"] = sorted(set(values["permissions"]))
    for field, value in values.items():
        setattr(staff, field, value)

    staff_id = staff.id
    try:
        await database.commit()
    except Exception:
        await database.rollback()
        raise

    updated = await get_staff(database, staff_id)
    assert updated is not None
    return updated


async def delete_staff(database: AsyncSession, staff: SalonStaff) -> None:
    try:
        await database.delete(staff)
        await database.commit()
    except Exception:
        await database.rollback()
        raise


# ─────────── Создание исполнителя ───────────

async def create_executor(
    database: AsyncSession,
    data: MasterCreate,
) -> SalonStaff:
    """Создаёт аккаунт сотрудника, членство и график по умолчанию.

    ОБНОВЛЕНО 21.12.2026: заменяет прежний ``crud.master.create_master``.
    Аккаунт получает роль ``staff`` (не ``master``), права — из шаблона
    ``master`` или явного списка ``data.permissions``. Услуги добавляются
    отдельно: до привязки услуги сотрудник не считается исполнителем.
    """
    permissions = (
        sorted(set(data.permissions))
        if data.permissions is not None
        else sorted(PERMISSION_TEMPLATES["master"])
    )

    try:
        user = User(
            full_name=data.full_name,
            email=str(data.email).lower(),
            phone=data.phone,
            hashed_password=hash_password(data.password),
            role=UserRole.STAFF,
        )
        database.add(user)
        await database.flush()  # получаем user.id

        staff = SalonStaff(
            user=user,
            salon_id=data.salon_id,
            permissions=permissions,
            description=data.description,
            is_active=True,
        )
        database.add(staff)
        await database.flush()  # получаем staff.id

        # График по умолчанию: иначе сотрудник не сможет принять запись.
        from app.crud.schedule import seed_default_schedule

        await seed_default_schedule(database, staff.id)

        staff_id = staff.id
        await database.commit()
    except Exception:
        await database.rollback()
        raise

    created = await get_staff_with_services(database, staff_id)
    assert created is not None
    return created


# ─────────── Исполнители ───────────

def executor_exists_clause():
    """SQL-условие «у сотрудника есть хотя бы одна услуга»."""
    return exists().where(staff_services.c.staff_id == SalonStaff.id)


async def list_executors(
    database: AsyncSession,
    salon_id: int,
    skip: int = 0,
    limit: int = 20,
    *,
    is_active: bool | None = True,
) -> Sequence[SalonStaff]:
    """Исполнители салона (сотрудники с услугами) — публичный список."""
    stmt = (
        select(SalonStaff)
        .where(SalonStaff.salon_id == salon_id)
        .where(executor_exists_clause())
        .options(
            selectinload(SalonStaff.user),
            selectinload(SalonStaff.services),
        )
        .order_by(SalonStaff.id)
        .offset(skip)
        .limit(limit)
    )
    if is_active is not None:
        stmt = stmt.where(SalonStaff.is_active.is_(is_active))
    result = await database.execute(stmt)
    return result.scalars().all()


async def count_executors(
    database: AsyncSession,
    salon_id: int,
    *,
    is_active: bool | None = True,
) -> int:
    stmt = (
        select(func.count())
        .select_from(SalonStaff)
        .where(SalonStaff.salon_id == salon_id)
        .where(executor_exists_clause())
    )
    if is_active is not None:
        stmt = stmt.where(SalonStaff.is_active.is_(is_active))
    return int((await database.execute(stmt)).scalar_one())


async def get_executor(
    database: AsyncSession, staff_id: int
) -> SalonStaff | None:
    """Исполнитель по id (сотрудник с услугами)."""
    result = await database.execute(
        select(SalonStaff)
        .where(SalonStaff.id == staff_id)
        .where(executor_exists_clause())
        .options(
            selectinload(SalonStaff.user),
            selectinload(SalonStaff.services),
        )
    )
    return result.scalar_one_or_none()


async def get_executors_for_service(
    database: AsyncSession,
    salon_id: int,
    service_id: int,
) -> Sequence[SalonStaff]:
    """Активные исполнители салона, оказывающие услугу."""
    result = await database.execute(
        select(SalonStaff)
        .join(staff_services, staff_services.c.staff_id == SalonStaff.id)
        .where(
            SalonStaff.salon_id == salon_id,
            SalonStaff.is_active.is_(True),
            staff_services.c.service_id == service_id,
        )
        .options(
            selectinload(SalonStaff.user),
            selectinload(SalonStaff.services),
        )
        .order_by(SalonStaff.id)
    )
    return result.scalars().all()


async def add_service_to_staff(
    database: AsyncSession,
    staff: SalonStaff,
    service: Service,
) -> None:
    """Идемпотентно привязывает услугу к исполнителю."""
    if service not in staff.services:
        staff.services.append(service)
        try:
            await database.commit()
        except Exception:
            await database.rollback()
            raise


async def remove_service_from_staff(
    database: AsyncSession,
    staff: SalonStaff,
    service: Service,
) -> None:
    """Идемпотентно убирает услугу у исполнителя."""
    if service in staff.services:
        staff.services.remove(service)
        try:
            await database.commit()
        except Exception:
            await database.rollback()
            raise


# ─────────── Клиенты салона ───────────

async def list_salon_clients(
    database: AsyncSession,
    salon_id: int,
    *,
    staff_id: int | None = None,
    limit: int = 100,
) -> list[SalonClientRead]:
    """Клиенты салона: сколько визитов и когда последний.

    ``staff_id`` ограничивает выборку записями конкретного исполнителя —
    так мастер видит только своих клиентов.
    """
    visits = func.count(Appointment.id).label("visits")
    last_visit = func.max(Appointment.start_time).label("last_visit_at")

    stmt = (
        select(User, visits, last_visit)
        .join(Appointment, Appointment.client_id == User.id)
        .join(SalonStaff, SalonStaff.id == Appointment.staff_id)
        .where(
            SalonStaff.salon_id == salon_id,
            Appointment.status != RecordStatus.CANCELLED,
        )
        .group_by(User.id)
        .order_by(last_visit.desc())
        .limit(limit)
    )
    if staff_id is not None:
        stmt = stmt.where(Appointment.staff_id == staff_id)

    result = await database.execute(stmt)
    return [
        SalonClientRead(
            id=user.id,
            full_name=user.full_name,
            phone=user.phone,
            email=user.email,
            visits=int(count),
            last_visit_at=last,
        )
        for user, count, last in result.all()
    ]


async def count_salon_appointments(
    database: AsyncSession,
    salon_id: int,
    *,
    date_from=None,
    date_to=None,
) -> int:
    """Количество записей салона за период (для аналитики)."""
    stmt = (
        select(func.count())
        .select_from(Appointment)
        .join(SalonStaff, SalonStaff.id == Appointment.staff_id)
        .where(SalonStaff.salon_id == salon_id)
    )
    if date_from is not None:
        stmt = stmt.where(Appointment.start_time >= date_from)
    if date_to is not None:
        stmt = stmt.where(Appointment.start_time <= date_to)
    return int((await database.execute(stmt)).scalar_one())


__all__ = [
    "add_service_to_staff",
    "count_executors",
    "count_salon_appointments",
    "create_executor",
    "create_membership",
    "delete_staff",
    "executor_exists_clause",
    "get_executor",
    "get_executors_for_service",
    "get_membership",
    "get_staff",
    "get_staff_by_user_id",
    "get_staff_with_services",
    "list_executors",
    "list_memberships_by_user",
    "list_salon_clients",
    "list_staff_by_salon",
    "lock_staff",
    "remove_service_from_staff",
    "update_staff",
]
