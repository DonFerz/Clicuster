"""CRUD салонов.

ОБНОВЛЕНО 20.12.2026 (Фаза 1 MVP):
  • салон привязан к городу (``city_id``), город загружается вместе с
    салоном — иначе Pydantic-схема ответа падала бы на lazy-load;
  • публичный каталог фильтруется по городу, типу и поисковой строке;
  • при создании салона владелец автоматически становится сотрудником
    точки с ролью ``owner`` — иначе он не увидел бы её в кабинете.
"""

from collections.abc import Sequence

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.exceptions import NotFoundError
from app.models.city import City
from app.models.enums import PERMISSION_TEMPLATES, SalonType
from app.models.salon import Salon
from app.models.staff import SalonStaff
from app.schemas.salon import SalonCreate, SalonUpdate


def _salon_load_options():
    """Единый набор eager-загрузок для ответа SalonRead."""
    return (
        selectinload(Salon.owner),
        selectinload(Salon.city),
    )


async def _get_salon_with_owner(
    database: AsyncSession, salon_id: int
) -> Salon | None:
    """Внутренний хелпер: загружает салон с владельцем и городом."""
    result = await database.execute(
        select(Salon)
        .where(Salon.id == salon_id)
        .options(*_salon_load_options())
    )
    return result.scalar_one_or_none()


async def create_salon(
    database: AsyncSession,
    data: SalonCreate,
    owner_id: int,
) -> Salon:
    """Создаёт салон от имени указанного владельца.

    Владелец сразу получает членство ``owner`` в ``salon_staff``.
    """
    salon = Salon(
        name=data.name,
        address=data.address,
        phone=data.phone,
        type=data.type,
        timezone=data.timezone,
        city_id=data.city_id,
        owner_id=owner_id,
    )
    database.add(salon)
    try:
        await database.flush()  # получаем salon.id
        database.add(
            SalonStaff(
                user_id=owner_id,
                salon_id=salon.id,
                # Владелец получает полный набор прав (см. enums.PERMISSION_TEMPLATES).
                permissions=sorted(PERMISSION_TEMPLATES["owner"]),
                is_active=True,
            )
        )
        await database.commit()
    except Exception:
        await database.rollback()
        raise

    created = await _get_salon_with_owner(database, salon.id)
    if created is None:  # салон успели удалить между commit и SELECT
        raise NotFoundError.by_id("Salon", salon.id)
    return created


async def get_salon(database: AsyncSession, salon_id: int) -> Salon | None:
    """Поиск салона по id. Владелец и город загружаются сразу."""
    return await _get_salon_with_owner(database, salon_id)


async def get_salons(
    database: AsyncSession,
    skip: int = 0,
    limit: int = 10,
    *,
    is_active: bool | None = None,
    city_id: int | None = None,
    salon_type: SalonType | None = None,
    query: str | None = None,
) -> Sequence[Salon]:
    """Список салонов с пагинацией и фильтрами каталога.

    ``query`` — поиск по названию и адресу без учёта регистра.
    """
    stmt = select(Salon).options(*_salon_load_options())
    if is_active is not None:
        stmt = stmt.where(Salon.is_active.is_(is_active))
    if city_id is not None:
        stmt = stmt.where(Salon.city_id == city_id)
    if salon_type is not None:
        stmt = stmt.where(Salon.type == salon_type)
    if query:
        pattern = f"%{query.strip().lower()}%"
        stmt = stmt.where(
            or_(
                func.lower(Salon.name).like(pattern),
                func.lower(func.coalesce(Salon.address, "")).like(pattern),
            )
        )
    result = await database.execute(
        stmt.order_by(Salon.id).offset(skip).limit(limit)
    )

    return result.scalars().all()


async def get_salons_by_owner(
    database: AsyncSession,
    owner_id: int,
    skip: int = 0,
    limit: int = 10,
) -> Sequence[Salon]:
    result = await database.execute(
        select(Salon)
        .where(Salon.owner_id == owner_id)
        .options(*_salon_load_options())
        .order_by(Salon.id)
        .offset(skip)
        .limit(limit)
    )
    return result.scalars().all()


async def count_salons(
    database: AsyncSession,
    *,
    is_active: bool | None = None,
    owner_id: int | None = None,
    city_id: int | None = None,
    salon_type: SalonType | None = None,
    query: str | None = None,
) -> int:
    """Количество салонов под фильтром (для пагинации)."""
    stmt = select(func.count()).select_from(Salon)
    if is_active is not None:
        stmt = stmt.where(Salon.is_active.is_(is_active))
    if owner_id is not None:
        stmt = stmt.where(Salon.owner_id == owner_id)
    if city_id is not None:
        stmt = stmt.where(Salon.city_id == city_id)
    if salon_type is not None:
        stmt = stmt.where(Salon.type == salon_type)
    if query:
        pattern = f"%{query.strip().lower()}%"
        stmt = stmt.where(
            or_(
                func.lower(Salon.name).like(pattern),
                func.lower(func.coalesce(Salon.address, "")).like(pattern),
            )
        )
    return int((await database.execute(stmt)).scalar_one())


async def update_salon(
    database: AsyncSession,
    salon: Salon,
    data: SalonUpdate,
) -> Salon:
    """Обновление переданных полей салона."""
    update_data = data.model_dump(exclude_unset=True)

    for field, value in update_data.items():
        setattr(salon, field, value)

    try:
        await database.commit()
    except Exception:
        await database.rollback()
        raise

    updated = await _get_salon_with_owner(database, salon.id)
    if updated is None:
        raise NotFoundError.by_id("Salon", salon.id)
    return updated


async def delete_salon(database: AsyncSession, salon: Salon) -> None:
    """Удаление салона."""
    try:
        await database.delete(salon)
        await database.commit()
    except Exception:
        await database.rollback()
        raise


async def get_city_or_none(
    database: AsyncSession, city_id: int | None
) -> City | None:
    """Проверка существования города при создании/обновлении салона."""
    if city_id is None:
        return None
    result = await database.execute(
        select(City).where(City.id == city_id)
    )
    return result.scalar_one_or_none()
