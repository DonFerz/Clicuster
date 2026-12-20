"""CRUD сотрудников салона (``salon_staff``).

ДОБАВЛЕНО 20.12.2026 (Фаза 1 MVP): членство пользователя в салоне с ролью
owner/admin/master, список рабочих точек, клиенты салона.

Правила (проверяются в API/ядре, не здесь):
  * владелец салона — всегда сотрудник с позицией owner (создаётся
    автоматически при создании салона и миграцией для существующих);
  * мастер — сотрудник с позицией master (создаётся при добавлении мастера);
  * администратор — сотрудник без профиля мастера.
"""

from collections.abc import Sequence
from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.appointment import Appointment
from app.models.enums import RecordStatus, StaffPosition
from app.models.master import Master
from app.models.salon import Salon
from app.models.staff import SalonStaff
from app.models.user import User
from app.schemas.staff import SalonClientRead, StaffUpdate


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
        .options(
            selectinload(SalonStaff.salon).selectinload(Salon.city),
        )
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
    """Сотрудники салона с контактами."""
    stmt = (
        select(SalonStaff)
        .where(SalonStaff.salon_id == salon_id)
        .options(selectinload(SalonStaff.user))
        .order_by(SalonStaff.position, SalonStaff.id)
    )
    if active_only:
        stmt = stmt.where(SalonStaff.is_active.is_(True))
    result = await database.execute(stmt)
    return result.scalars().all()


async def get_staff(database: AsyncSession, staff_id: int) -> SalonStaff | None:
    result = await database.execute(
        select(SalonStaff)
        .where(SalonStaff.id == staff_id)
        .options(selectinload(SalonStaff.user))
    )
    return result.scalar_one_or_none()


async def create_membership(
    database: AsyncSession,
    *,
    user_id: int,
    salon_id: int,
    position: StaffPosition,
    commit: bool = True,
) -> SalonStaff:
    """Создаёт членство. Идемпотентно по паре (user_id, salon_id)."""
    existing = await get_membership(database, user_id, salon_id)
    if existing is not None:
        existing.position = position
        existing.is_active = True
        if commit:
            await database.commit()
            await database.refresh(existing)
        return existing

    membership = SalonStaff(
        user_id=user_id,
        salon_id=salon_id,
        position=position,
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
    data: StaffUpdate,
) -> SalonStaff:
    for field, value in data.model_dump(exclude_unset=True).items():
        setattr(staff, field, value)

    staff_id = staff.id
    try:
        await database.commit()
    except Exception:
        await database.rollback()
        raise

    updated = await get_staff(database, staff_id)
    assert updated is not None  # только что обновляли в этой транзакции
    return updated


async def delete_staff(database: AsyncSession, staff: SalonStaff) -> None:
    try:
        await database.delete(staff)
        await database.commit()
    except Exception:
        await database.rollback()
        raise


async def list_salon_clients(
    database: AsyncSession,
    salon_id: int,
    *,
    master_id: int | None = None,
    limit: int = 100,
) -> list[SalonClientRead]:
    """Клиенты салона: кто записывался, сколько раз и когда последний раз.

    ``master_id`` ограничивает выборку записями конкретного мастера —
    так мастер видит только своих клиентов.
    """
    visits = func.count(Appointment.id).label("visits")
    last_visit = func.max(Appointment.start_time).label("last_visit_at")

    stmt = (
        select(User, visits, last_visit)
        .join(Appointment, Appointment.client_id == User.id)
        .join(Master, Master.id == Appointment.master_id)
        .where(
            Master.salon_id == salon_id,
            Appointment.status != RecordStatus.CANCELLED,
        )
        .group_by(User.id)
        .order_by(last_visit.desc())
        .limit(limit)
    )
    if master_id is not None:
        stmt = stmt.where(Appointment.master_id == master_id)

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
    date_from: datetime | None = None,
    date_to: datetime | None = None,
) -> int:
    """Количество записей салона за период (для аналитики)."""
    stmt = (
        select(func.count())
        .select_from(Appointment)
        .join(Master, Master.id == Appointment.master_id)
        .where(Master.salon_id == salon_id)
    )
    if date_from is not None:
        stmt = stmt.where(Appointment.start_time >= date_from)
    if date_to is not None:
        stmt = stmt.where(Appointment.start_time <= date_to)
    return int((await database.execute(stmt)).scalar_one())


__all__ = [
    "count_salon_appointments",
    "create_membership",
    "delete_staff",
    "get_membership",
    "get_staff",
    "list_memberships_by_user",
    "list_salon_clients",
    "list_staff_by_salon",
    "update_staff",
]
