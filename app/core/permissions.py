"""Права доступа внутри салона.

ДОБАВЛЕНО 20.12.2026 (Фаза 1 MVP): единая точка ответа на вопрос «что этот
человек может в этом салоне». Раньше проверки были разбросаны по роутерам
и знали только про ``owner_id``.

Модель:
  * платформенный администратор (``UserRole.ADMIN``) — полный доступ везде;
  * владелец салона (``salons.owner_id``) — позиция ``owner``;
  * сотрудник (``salon_staff``) — позиция из членства;
  * остальные — доступа нет.

Позиции:
  * ``owner``  — полный доступ, аналитика, управление персоналом;
  * ``admin``  — все записи всех мастеров точки, расписание, услуги;
  * ``master`` — только свои записи.
"""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import PermissionDeniedError
from app.crud.salon import get_salon as crud_get_salon
from app.crud.staff import get_membership
from app.models.enums import StaffPosition, UserRole
from app.models.salon import Salon
from app.models.user import User


def is_platform_admin(user: User) -> bool:
    """Супер-админ платформы (не заведения)."""
    return user.role == UserRole.ADMIN


async def get_salon_role(
    database: AsyncSession,
    user: User,
    salon: Salon | int,
) -> StaffPosition | None:
    """Роль пользователя в салоне или None, если доступа нет."""
    if isinstance(salon, int):
        salon_obj = await crud_get_salon(database, salon)
        if salon_obj is None:
            return None
        salon = salon_obj

    if is_platform_admin(user):
        return StaffPosition.OWNER

    if salon.owner_id == user.id:
        return StaffPosition.OWNER

    membership = await get_membership(database, user.id, salon.id)
    if membership is None or not membership.is_active:
        return None
    return membership.position


async def require_salon_role(
    database: AsyncSession,
    user: User,
    salon: Salon | int,
    *allowed: StaffPosition,
) -> StaffPosition:
    """Возвращает роль или бросает 403 с понятным текстом."""
    role = await get_salon_role(database, user, salon)
    if role is None:
        raise PermissionDeniedError(
            "You are not a staff member of this salon"
        )
    if allowed and role not in allowed:
        allowed_values = ", ".join(sorted(p.value for p in allowed))
        raise PermissionDeniedError(
            f"Role '{role.value}' is not allowed here (required: {allowed_values})"
        )
    return role


# ─────────── Возможности по позиции ───────────

def can_view_all_appointments(role: StaffPosition | None) -> bool:
    """Видит записи всех мастеров точки (владелец/администратор)."""
    return role in (StaffPosition.OWNER, StaffPosition.ADMIN)


def can_manage_salon(role: StaffPosition | None) -> bool:
    """Меняет настройки салона, услуги, мастеров."""
    return role in (StaffPosition.OWNER, StaffPosition.ADMIN)


def can_manage_staff(role: StaffPosition | None) -> bool:
    """Управляет персоналом и ролями (только владелец)."""
    return role == StaffPosition.OWNER


def can_view_analytics(role: StaffPosition | None) -> bool:
    """Смотрит аналитику (только владелец)."""
    return role == StaffPosition.OWNER


__all__ = [
    "can_manage_salon",
    "can_manage_staff",
    "can_view_all_appointments",
    "can_view_analytics",
    "get_salon_role",
    "is_platform_admin",
    "require_salon_role",
]
