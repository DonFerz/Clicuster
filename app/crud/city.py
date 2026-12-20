"""CRUD справочника городов.

ДОБАВЛЕНО 20.12.2026 (Фаза 1 MVP): города — первый шаг каталога клиента.
"""

from collections.abc import Sequence

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.city import City


async def list_cities(
    database: AsyncSession,
    *,
    active_only: bool = True,
) -> Sequence[City]:
    """Список городов по алфавиту.

    ``active_only=True`` — только опубликованные (для клиента);
    владельцу/админу можно отдать все, чтобы видеть скрытые.
    """
    stmt = select(City)
    if active_only:
        stmt = stmt.where(City.is_active.is_(True))
    result = await database.execute(stmt.order_by(City.name))
    return result.scalars().all()


async def get_city(database: AsyncSession, city_id: int) -> City | None:
    result = await database.execute(
        select(City).where(City.id == city_id)
    )
    return result.scalar_one_or_none()


__all__ = ["get_city", "list_cities"]
