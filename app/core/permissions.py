"""Права доступа внутри салона (рефакторинг «один аккаунт + права»).

ОБНОВЛЕНО 21.12.2026: вместо жёстких позиций owner/admin/master — набор
прав (``Permission``), который владелец выдаёт и забирает индивидуально.

Модель:
  * администратор платформы (``UserRole.ADMIN``) — полный набор везде;
  * владелец салона (``salons.owner_id``) — полный набор в своём салоне;
  * сотрудник (``salon_staff``) — ровно те права, что записаны в
    ``permissions``;
  * остальные — доступа нет.

Проверки в роутерах:

    perms = await require_permission(db, user, salon, "appointments.manage")
    if has_permission(perms, "analytics.view"): ...
"""

from __future__ import annotations

from collections.abc import Sequence

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import PermissionDeniedError
from app.crud.salon import get_salon as crud_get_salon
from app.crud.staff import get_membership, list_memberships_by_user
from app.models.enums import ALL_PERMISSIONS, Permission, UserRole
from app.models.salon import Salon
from app.models.staff import SalonStaff
from app.models.user import User


def is_platform_admin(user: User) -> bool:
    """Администратор платформы Clicuster (не заведения)."""
    return user.role == UserRole.ADMIN


def _clean(permissions: Sequence[str] | None) -> set[str]:
    """Отбрасывает неизвестные коды (на случай старых данных)."""
    if not permissions:
        return set()
    return {p for p in permissions if p in ALL_PERMISSIONS}


async def get_salon_permissions(
    database: AsyncSession,
    user: User,
    salon: Salon | int,
) -> set[str] | None:
    """Набор прав пользователя в салоне или None, если доступа нет."""
    if isinstance(salon, int):
        salon_obj = await crud_get_salon(database, salon)
        if salon_obj is None:
            return None
        salon = salon_obj

    if is_platform_admin(user):
        return set(ALL_PERMISSIONS)

    if salon.owner_id == user.id:
        return set(ALL_PERMISSIONS)

    membership = await get_membership(database, user.id, salon.id)
    if membership is None or not membership.is_active:
        return None
    return _clean(membership.permissions)


async def require_permission(
    database: AsyncSession,
    user: User,
    salon: Salon | int,
    *required: Permission | str,
) -> set[str]:
    """Возвращает набор прав или бросает 403.

    ``required`` — одно или несколько прав; достаточно любого из них
    (удобно для «владелец или администратор»).
    """
    perms = await get_salon_permissions(database, user, salon)
    if perms is None:
        raise PermissionDeniedError(
            "You are not a staff member of this salon"
        )
    if required:
        needed = {p.value if isinstance(p, Permission) else p for p in required}
        if not (perms & needed):
            allowed = ", ".join(sorted(needed))
            raise PermissionDeniedError(
                f"Missing permission: one of {allowed}"
            )
    return perms


def has_permission(
    perms: set[str] | None,
    *required: Permission | str,
) -> bool:
    """True, если есть хотя бы одно из прав (пустой список — просто доступ)."""
    if perms is None:
        return False
    if not required:
        return True
    needed = {p.value if isinstance(p, Permission) else p for p in required}
    return bool(perms & needed)


async def get_view_all_salon_ids(
    database: AsyncSession,
    user: User,
) -> list[int]:
    """Салоны, где пользователь видит все записи (право view_all).

    Используется фильтром записей: без права он видит только свои записи,
    с правом — всю точку.
    """
    if is_platform_admin(user):
        # Платформенный админ видит всё через include_all, список не нужен.
        return []

    memberships = await list_memberships_by_user(database, user.id)
    return [
        membership.salon_id
        for membership in memberships
        if Permission.APPOINTMENTS_VIEW_ALL.value
        in _clean(membership.permissions)
    ]


async def is_salon_staff(
    database: AsyncSession,
    user: User,
    salon_id: int,
) -> bool:
    """Есть ли у пользователя любой доступ к салону (любое право)."""
    return await get_salon_permissions(database, user, salon_id) is not None


async def memberships_with_permission(
    database: AsyncSession,
    user: User,
    permission: Permission | str,
) -> list[SalonStaff]:
    """Членства пользователя, где выдано указанное право."""
    value = permission.value if isinstance(permission, Permission) else permission
    result = await database.execute(
        select(SalonStaff).where(SalonStaff.user_id == user.id)
    )
    return [
        membership
        for membership in result.scalars().all()
        if membership.is_active and value in _clean(membership.permissions)
    ]


__all__ = [
    "get_salon_permissions",
    "get_view_all_salon_ids",
    "has_permission",
    "is_platform_admin",
    "is_salon_staff",
    "memberships_with_permission",
    "require_permission",
]
