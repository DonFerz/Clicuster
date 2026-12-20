"""HTTP-роутер салонов.

ОБНОВЛЕНО 20.12.2026 (Фаза 1 MVP):
  • каталог фильтруется по городу, типу и поисковой строке;
  • добавлен ``GET /salons/{id}/availability`` — свободные окна «по времени»
    (кто из мастеров свободен), второй сценарий клиента;
  • редактирование салона разрешено владельцу и администратору точки
    (``salon_staff``), а не только владельцу;
  • при создании проверяется существование города.
"""

import logging
from datetime import date
from typing import Annotated

from fastapi import APIRouter, Path, Query, Response, status
from sqlalchemy.exc import IntegrityError

from app.core.exceptions import (
    ConflictError,
    NotFoundError,
    PermissionDeniedError,
    ValidationError,
)
from app.core.permissions import (
    can_manage_salon,
    get_salon_role,
)
from app.core.scheduling import get_salon_availability
from app.crud.salon import (
    count_salons,
    get_city_or_none,
    get_salon,
    get_salons,
    get_salons_by_owner,
)
from app.crud.salon import (
    create_salon as create_salon_crud,
)
from app.crud.salon import (
    delete_salon as delete_salon_crud,
)
from app.crud.salon import (
    update_salon as update_salon_crud,
)
from app.dependencies import (
    CurrentUser,
    DbSession,
    PaginationDep,
)
from app.models.enums import SalonType
from app.models.salon import Salon
from app.models.user import User
from app.schemas import (
    SalonAvailabilityResponse,
    SalonCreate,
    SalonRead,
    SalonUpdate,
)

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/salons",
    tags=["salons"],
)

# Положительный int для path-параметров (отсекает 0 и отрицательные до CRUD).
SalonId = Annotated[
    int,
    Path(ge=1, description="Идентификатор салона (положительное целое)"),
]


# ─────────── Хелпер ───────────

async def _ensure_can_edit(
    db: DbSession,
    salon: Salon,
    user: User,
) -> None:
    """Пускает владельца или администратора салона. Иначе 403."""
    role = await get_salon_role(db, user, salon)
    if can_manage_salon(role):
        return
    raise PermissionDeniedError(
        "Only salon owner or salon admin can modify this salon"
    )


# ─────────── Публичные: список и один ───────────

@router.get(
    "",
    response_model=list[SalonRead],
    summary="Список салонов (каталог)",
)
async def list_salons(
    db: DbSession,
    pagination: PaginationDep,
    response: Response,
    city_id: Annotated[
        int | None,
        Query(ge=1, description="Фильтр по городу"),
    ] = None,
    type_filter: Annotated[
        SalonType | None,
        Query(alias="type", description="Тип заведения"),
    ] = None,
    q: Annotated[
        str | None,
        Query(max_length=120, description="Поиск по названию и адресу"),
    ] = None,
) -> list[Salon]:
    """Публичный каталог активных салонов.

    Клиент выбирает город, затем заведение. Поиск ``q`` — по названию
    и адресу без учёта регистра.
    """
    salons = await get_salons(
        db,
        skip=pagination.skip,
        limit=pagination.limit,
        is_active=True,
        city_id=city_id,
        salon_type=type_filter,
        query=q,
    )
    response.headers["X-Total-Count"] = str(
        await count_salons(
            db,
            is_active=True,
            city_id=city_id,
            salon_type=type_filter,
            query=q,
        )
    )
    return list(salons)


@router.get(
    "/my",
    response_model=list[SalonRead],
    summary="Мои салоны (как владельца)",
)
async def list_my_salons(
    db: DbSession,
    current_user: CurrentUser,
    pagination: PaginationDep,
    response: Response,
) -> list[Salon]:
    salons = await get_salons_by_owner(
        db,
        current_user.id,
        skip=pagination.skip,
        limit=pagination.limit,
    )
    response.headers["X-Total-Count"] = str(
        await count_salons(db, owner_id=current_user.id)
    )
    return list(salons)


# ─────────── Свободные окна по времени ───────────
# ВАЖНО: объявлен ДО /{salon_id}, иначе «availability» попадёт в path-параметр.

@router.get(
    "/{salon_id}/availability",
    response_model=SalonAvailabilityResponse,
    summary="Свободные окна салона по времени",
)
async def salon_availability(
    salon_id: SalonId,
    db: DbSession,
    service_id: Annotated[int, Query(ge=1, description="Услуга")],
    date_from: Annotated[
        date | None,
        Query(description="Первый день периода (по умолчанию сегодня)"),
    ] = None,
    date_to: Annotated[
        date | None,
        Query(description="Последний день периода (по умолчанию +6 дней)"),
    ] = None,
) -> SalonAvailabilityResponse:
    """Слоты салона с указанием свободных мастеров.

    Сценарий клиента «удобное время — не важно к кому»: для каждого времени
    возвращается список мастеров, у которых оно свободно.
    """
    return await get_salon_availability(
        db,
        salon_id=salon_id,
        service_id=service_id,
        date_from=date_from,
        date_to=date_to,
    )


# ВАЖНО: все статические пути (/my, /featured, ...) должны быть
# объявлены ДО этого параметрического роута, иначе они будут
# матчиться как {salon_id} и падать с 422.
@router.get(
    "/{salon_id}",
    response_model=SalonRead,
    summary="Салон по id",
)
async def get_salon_by_id(
    salon_id: SalonId,
    db: DbSession,
) -> Salon:
    """Публичная информация о салоне."""
    salon = await get_salon(db, salon_id)
    if salon is None:
        raise NotFoundError.by_id("Salon", salon_id)
    return salon


# ─────────── Создание ───────────

@router.post(
    "",
    response_model=SalonRead,
    status_code=status.HTTP_201_CREATED,
    summary="Создать салон",
)
async def create_new_salon(
    data: SalonCreate,
    db: DbSession,
    current_user: CurrentUser,
) -> Salon:
    """Создаёт салон. Текущий пользователь становится его владельцем.

    Владелец автоматически получает членство ``owner`` в ``salon_staff``,
    поэтому сразу видит точку в кабинете сотрудника.
    """
    if data.city_id is not None:
        city = await get_city_or_none(db, data.city_id)
        if city is None:
            raise ValidationError(
                "City not found",
                fields={"city_id": "unknown city"},
            )

    salon = await create_salon_crud(db, data, owner_id=current_user.id)
    logger.info(
        "Salon created: id=%s owner_id=%s by user_id=%s",
        salon.id,
        salon.owner_id,
        current_user.id,
    )
    return salon


# ─────────── Обновление ───────────

@router.patch(
    "/{salon_id}",
    response_model=SalonRead,
    summary="Обновить салон (владелец или администратор)",
)
async def update_existing_salon(
    salon_id: SalonId,
    data: SalonUpdate,
    db: DbSession,
    current_user: CurrentUser,
) -> Salon:
    """Обновляет салон. Доступно владельцу или администратору точки."""
    salon = await get_salon(db, salon_id)
    if salon is None:
        raise NotFoundError.by_id("Salon", salon_id)

    await _ensure_can_edit(db, salon, current_user)

    if data.city_id is not None:
        city = await get_city_or_none(db, data.city_id)
        if city is None:
            raise ValidationError(
                "City not found",
                fields={"city_id": "unknown city"},
            )

    updated = await update_salon_crud(db, salon, data)
    logger.info(
        "Salon updated: id=%s by user_id=%s",
        salon_id,
        current_user.id,
    )
    return updated


# ─────────── Удаление ───────────

@router.delete(
    "/{salon_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Удалить салон (владелец или админ)",
)
async def delete_existing_salon(
    salon_id: SalonId,
    db: DbSession,
    current_user: CurrentUser,
) -> None:
    """Удаляет салон вместе с его мастерами и услугами (cascade).

    Если в салоне есть записи (appointments), удаление отклоняется с 409 —
    историю визитов нельзя потерять случайно.
    """
    # id сохраняется заранее: после rollback ORM-объект current_user
    # просрочен, и обращение к нему в логе давало MissingGreenlet.
    actor_id = current_user.id

    salon = await get_salon(db, salon_id)
    if salon is None:
        raise NotFoundError.by_id("Salon", salon_id)

    await _ensure_can_edit(db, salon, current_user)

    try:
        await delete_salon_crud(db, salon)
    except IntegrityError:
        logger.warning(
            "Salon delete conflict: id=%s by user_id=%s",
            salon_id,
            actor_id,
        )
        raise ConflictError(
            "Cannot delete salon: it has related appointments. "
            "Deactivate it instead."
        ) from None

    logger.info(
        "Salon deleted: id=%s by user_id=%s",
        salon_id,
        actor_id,
    )


__all__ = ["router"]
