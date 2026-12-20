"""HTTP-роутер мастеров салона.

Создание мастера = создание User + Master в одной транзакции
(см. app/crud/master.py::create_master).

Права:
- владелец салона управляет всеми мастерами своего салона;
- сам мастер редактирует свой профиль (position, description),
  но не может менять salon_id и is_active;
- админ управляет любыми мастерами.

ОБНОВЛЕНО 26.11.2026 (доведение до MVP):
  • добавлены эндпоинты рабочего графика: GET/PUT /masters/{id}/schedule
    и CRUD отпусков /masters/{id}/time-off;
  • новый мастер автоматически получает график по умолчанию (пн–вс,
    10:00–20:00 в часовом поясе салона), иначе после включения проверки
    расписания он не смог бы принять ни одной записи;
  • публичный список по-прежнему отдаёт только активных мастеров
    активных салонов и заголовок X-Total-Count.
"""

import logging
from typing import Annotated

from fastapi import APIRouter, Path, Query, Response, status
from pydantic import AwareDatetime
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import (
    ConflictError,
    NotFoundError,
    PermissionDeniedError,
)
from app.core.permissions import can_manage_salon, get_salon_role
from app.core.scheduling import (
    add_time_off,
    get_schedule,
    list_time_off,
    remove_time_off,
    update_schedule,
)
from app.crud.master import (
    add_service_to_master,
    count_masters,
    get_master,
    get_master_with_services,
    get_masters,
    get_masters_by_salon,
    remove_service_from_master,
)
from app.crud.master import (
    create_master as create_master_crud,
)
from app.crud.master import (
    delete_master as delete_master_crud,
)
from app.crud.master import (
    update_master as update_master_crud,
)
from app.crud.salon import get_salon
from app.crud.service import get_service
from app.dependencies import (
    CurrentUser,
    DbSession,
    PaginationDep,
)
from app.models.master import Master
from app.models.salon import Salon
from app.models.user import User
from app.schemas import (
    MasterCreate,
    MasterRead,
    MasterUpdate,
    ScheduleRead,
    ScheduleUpdate,
    TimeOffCreate,
    TimeOffRead,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/masters", tags=["masters"])

MasterId = Annotated[
    int,
    Path(ge=1, description="Идентификатор мастера (положительное целое)"),
]
ServiceId = Annotated[
    int,
    Path(ge=1, description="Идентификатор услуги (положительное целое)"),
]


# ─────────── Хелперы ───────────

async def _ensure_can_manage_salon(
    db: AsyncSession,
    salon: Salon,
    user: User,
) -> None:
    """Пускает владельца или администратора салона. Иначе 403.

    ОБНОВЛЕНО 20.12.2026: учитывает ``salon_staff`` — администратор точки
    тоже управляет мастерами (по макету у него расширенные права).
    """
    role = await get_salon_role(db, user, salon)
    if can_manage_salon(role):
        return
    raise PermissionDeniedError(
        "Only salon owner or salon admin can manage masters of this salon"
    )


async def _ensure_can_edit_master(
    db: AsyncSession,
    master: Master,
    salon: Salon,
    user: User,
) -> None:
    """Пускает владельца, администратора, самого мастера или админа."""
    if master.user_id == user.id:
        return
    role = await get_salon_role(db, user, salon)
    if can_manage_salon(role):
        return
    raise PermissionDeniedError(
        "Only salon owner, salon admin, the master himself, or platform "
        "admin can edit this master"
    )


async def _is_owner_or_admin(
    db: AsyncSession,
    salon: Salon,
    user: User,
) -> bool:
    """True, если пользователь — владелец или администратор салона."""
    role = await get_salon_role(db, user, salon)
    return can_manage_salon(role)


async def _get_salon_or_404(db: AsyncSession, salon_id: int) -> Salon:
    """Достаёт салон или бросает 404."""
    salon = await get_salon(db, salon_id)
    if salon is None:
        raise NotFoundError.by_id("Salon", salon_id)
    return salon


async def _get_master_or_404(db: AsyncSession, master_id: int) -> Master:
    """Достаёт мастера или бросает 404."""
    master = await get_master(db, master_id)
    if master is None:
        raise NotFoundError.by_id("Master", master_id)
    return master


# ─────────── Публичные: список и один ───────────

@router.get(
    "",
    response_model=list[MasterRead],
    summary="Список мастеров (с фильтром по салону)",
)
async def list_masters(
    db: DbSession,
    pagination: PaginationDep,
    response: Response,
    salon_id: Annotated[
        int | None,
        Query(ge=1, description="Фильтр: мастера конкретного салона"),
    ] = None,
    include_inactive: Annotated[
        bool,
        Query(description="Показывать уволенных (is_active=false) мастеров"),
    ] = False,
) -> list[Master]:
    """Публичный список мастеров.

    Без `salon_id` — все мастера с пагинацией.
    С `salon_id` — мастера конкретного салона.
    """
    active_filter: bool | None = None if include_inactive else True

    if salon_id is not None:
        masters = await get_masters_by_salon(
            db,
            salon_id=salon_id,
            skip=pagination.skip,
            limit=pagination.limit,
            is_active=active_filter,
        )
    else:
        masters = await get_masters(
            db,
            skip=pagination.skip,
            limit=pagination.limit,
            is_active=active_filter,
        )

    response.headers["X-Total-Count"] = str(
        await count_masters(db, salon_id=salon_id, is_active=active_filter)
    )
    return list(masters)


@router.get(
    "/{master_id}",
    response_model=MasterRead,
    summary="Мастер по id",
)
async def get_master_by_id(
    master_id: MasterId,
    db: DbSession,
) -> Master:
    """Публичная информация о мастере."""
    return await _get_master_or_404(db, master_id)


# ─────────── Создание ───────────

@router.post(
    "",
    response_model=MasterRead,
    status_code=status.HTTP_201_CREATED,
    summary="Создать мастера (владелец салона или админ)",
)
async def create_new_master(
    data: MasterCreate,
    db: DbSession,
    current_user: CurrentUser,
) -> Master:
    """Создаёт User + Master в одной транзакции.

    Email должен быть уникален — иначе 409.
    Права проверяются на салон (`data.salon_id`).
    """
    # ВАЖНО (проверено 26.11.2026): id сохраняется в локальную переменную ДО работы
    # с БД — после rollback ORM-объект current_user «протухает», и обращение
    # к current_user.id в логе вызывало MissingGreenlet → 500 вместо 409.
    actor_id = current_user.id

    salon = await _get_salon_or_404(db, data.salon_id)
    await _ensure_can_manage_salon(db, salon, current_user)
    if not salon.is_active:
        raise ConflictError("Cannot add a master to an inactive salon")

    try:
        master = await create_master_crud(db, data)
    except IntegrityError as exc:
        # Различаем по constraint name. str(exc.orig) у asyncpg
        # содержит имя нарушенного constraint'а (например,
        # "duplicate key value violates unique constraint \"ix_users_email\"").
        msg = str(exc.orig).lower()
        logger.warning(
            "Master create IntegrityError: %s (by user_id=%s)",
            exc.orig,
            actor_id,
        )
        if "email" in msg:
            raise ConflictError(
                "User with this email already exists"
            ) from None
        if "salon_id" in msg or "foreign key" in msg:
            raise ConflictError(
                "Salon does not exist (was it deleted?)"
            ) from None
        # Неизвестный constraint — не маскируем, пусть уйдёт как 500.
        raise

    logger.info(
        "Master created: id=%s user_id=%s salon_id=%s by user_id=%s",
        master.id,
        master.user_id,
        master.salon_id,
        current_user.id,
    )
    return master


# ─────────── Обновление ───────────

@router.patch(
    "/{master_id}",
    response_model=MasterRead,
    summary="Обновить мастера (владелец салона, сам мастер или админ)",
)
async def update_existing_master(
    master_id: MasterId,
    data: MasterUpdate,
    db: DbSession,
    current_user: CurrentUser,
) -> Master:
    """Обновляет профиль мастера.

    Доступно владельцу салона, самому мастеру или админу.

    Сам мастер может менять только `position` и `description`.
    Поля `salon_id` и `is_active` доступны только владельцу салона
    или админу — иначе мастер мог бы самовольно перевести себя
    в чужой салон или снять блокировку.
    """
    # ВАЖНО (проверено 26.11.2026): см. комментарий в create_new_master про rollback.
    actor_id = current_user.id

    master = await _get_master_or_404(db, master_id)
    salon = await _get_salon_or_404(db, master.salon_id)
    await _ensure_can_edit_master(db, master, salon, current_user)

    # Если это не owner/admin (значит, сам мастер) — запрещаем менять
    # привилегированные поля. Проверяем именно то, что клиент прислал
    # (model_fields_set), а не всё Optional-поле.
    if not await _is_owner_or_admin(db, salon, current_user):
        forbidden_fields = {"salon_id", "is_active"} & data.model_fields_set
        if forbidden_fields:
            raise PermissionDeniedError(
                "Cannot change fields: "
                + ", ".join(sorted(forbidden_fields))
            )

    try:
        updated = await update_master_crud(db, master, data)
    except IntegrityError as exc:
        msg = str(exc.orig).lower()
        logger.warning(
            "Master update IntegrityError: %s (by user_id=%s)",
            exc.orig,
            actor_id,
        )
        if "salon_id" in msg or "foreign key" in msg:
            raise ConflictError(
                "Salon does not exist (was it deleted?)"
            ) from None
        raise

    logger.info(
        "Master updated: id=%s by user_id=%s",
        master_id,
        current_user.id,
    )
    return updated


# ─────────── Удаление ───────────

@router.delete(
    "/{master_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Удалить мастера (владелец салона или админ)",
)
async def delete_existing_master(
    master_id: MasterId,
    db: DbSession,
    current_user: CurrentUser,
) -> None:
    """Удаляет профиль мастера.

    Учётная запись User остаётся.

    Если на мастера ссылаются `appointments` без ON DELETE CASCADE,
    удаление отклоняется с 409 Conflict.
    """
    # ВАЖНО (проверено 26.11.2026): см. комментарий в create_new_master про rollback.
    actor_id = current_user.id

    master = await _get_master_or_404(db, master_id)
    salon = await _get_salon_or_404(db, master.salon_id)
    await _ensure_can_manage_salon(db, salon, current_user)

    try:
        await delete_master_crud(db, master)
    except IntegrityError as exc:
        logger.warning(
            "Master delete IntegrityError: %s (by user_id=%s)",
            exc.orig,
            actor_id,
        )
        raise ConflictError(
            "Cannot delete master: it has related appointments. "
            "Deactivate the master instead."
        ) from None

    logger.info(
        "Master deleted: id=%s by user_id=%s",
        master_id,
        current_user.id,
    )


# ─────────── Управление услугами мастера ───────────

@router.post(
    "/{master_id}/services/{service_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Добавить услугу мастеру (владелец салона или админ)",
)
async def attach_service(
    master_id: MasterId,
    service_id: ServiceId,
    db: DbSession,
    current_user: CurrentUser,
) -> None:
    """Привязывает услугу к мастеру.

    Услуга должна принадлежать тому же салону, что и мастер.
    Идемпотентно: если услуга уже привязана — no-op.
    """
    master = await get_master_with_services(db, master_id)
    if master is None:
        raise NotFoundError.by_id("Master", master_id)

    service = await get_service(db, service_id)
    if service is None:
        raise NotFoundError.by_id("Service", service_id)

    if service.salon_id != master.salon_id:
        raise PermissionDeniedError(
            "Service belongs to a different salon"
        )

    salon = await _get_salon_or_404(db, master.salon_id)
    await _ensure_can_manage_salon(db, salon, current_user)

    await add_service_to_master(db, master, service)
    logger.info(
        "Master service attached: master_id=%s service_id=%s by user_id=%s",
        master_id,
        service_id,
        current_user.id,
    )


@router.delete(
    "/{master_id}/services/{service_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Убрать услугу у мастера (владелец салона или админ)",
)
async def detach_service(
    master_id: MasterId,
    service_id: ServiceId,
    db: DbSession,
    current_user: CurrentUser,
) -> None:
    """Убирает привязку услуги к мастеру.

    Идемпотентно: если услуга не привязана — no-op.
    """
    master = await get_master_with_services(db, master_id)
    if master is None:
        raise NotFoundError.by_id("Master", master_id)

    service = await get_service(db, service_id)
    if service is None:
        raise NotFoundError.by_id("Service", service_id)

    salon = await _get_salon_or_404(db, master.salon_id)
    await _ensure_can_manage_salon(db, salon, current_user)

    await remove_service_from_master(db, master, service)
    logger.info(
        "Master service detached: master_id=%s service_id=%s by user_id=%s",
        master_id,
        service_id,
        current_user.id,
    )


# ─────────── Рабочий график (добавлено 26.11.2026) ───────────

@router.get(
    "/{master_id}/schedule",
    response_model=ScheduleRead,
    summary="Рабочий график мастера (публичный)",
)
async def read_master_schedule(
    master_id: MasterId,
    db: DbSession,
) -> ScheduleRead:
    """Возвращает недельный график мастера и перерывы.

    Время в ответе — локальное для салона (поле `timezone`). Данные публичные:
    клиенту нужно понимать, когда мастер работает.
    """
    return await get_schedule(db, master_id)


@router.put(
    "/{master_id}/schedule",
    response_model=ScheduleRead,
    summary="Заменить рабочий график (владелец салона, сам мастер или админ)",
)
async def replace_master_schedule(
    master_id: MasterId,
    data: ScheduleUpdate,
    db: DbSession,
    current_user: CurrentUser,
) -> ScheduleRead:
    """Полностью заменяет график и перерывы.

    Пустой список `items` = у мастера нет рабочих дней: записаться к нему
    нельзя. Изменение графика не удаляет уже созданные записи — они
    остаются в календаре, но новые слоты вне графика недоступны.
    """
    schedule = await update_schedule(db, master_id, current_user, data)
    logger.info(
        "Master schedule replaced: master_id=%s days=%s by user_id=%s",
        master_id,
        len(data.items),
        current_user.id,
    )
    return schedule


# ─────────── Отпуска / отсутствия ───────────

@router.get(
    "/{master_id}/time-off",
    response_model=list[TimeOffRead],
    summary="Отпуска и отсутствия мастера",
)
async def read_master_time_off(
    master_id: MasterId,
    db: DbSession,
    date_from: Annotated[
        AwareDatetime | None,
        Query(description="Начало периода фильтра"),
    ] = None,
    date_to: Annotated[
        AwareDatetime | None,
        Query(description="Конец периода фильтра"),
    ] = None,
) -> list[TimeOffRead]:
    """Список отпусков/больничных/личных отсутствий мастера."""
    return await list_time_off(
        db, master_id, date_from=date_from, date_to=date_to
    )


@router.post(
    "/{master_id}/time-off",
    response_model=TimeOffRead,
    status_code=status.HTTP_201_CREATED,
    summary="Добавить отсутствие (отпуск, больничный)",
)
async def create_master_time_off(
    master_id: MasterId,
    data: TimeOffCreate,
    db: DbSession,
    current_user: CurrentUser,
) -> TimeOffRead:
    """Добавляет отсутствие мастера.

    В этот интервал новые записи создать нельзя (`ensure_bookable` вернёт
    422), а уже существующие остаются — владельцу нужно перенести их самому.
    """
    item = await add_time_off(db, master_id, current_user, data)
    logger.info(
        "Master time off created: master_id=%s id=%s by user_id=%s",
        master_id,
        item.id,
        current_user.id,
    )
    return item


@router.delete(
    "/{master_id}/time-off/{time_off_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Удалить отсутствие",
)
async def delete_master_time_off(
    master_id: MasterId,
    time_off_id: Annotated[int, Path(ge=1)],
    db: DbSession,
    current_user: CurrentUser,
) -> None:
    """Удаляет запись об отсутствии мастера."""
    await remove_time_off(db, master_id, time_off_id, current_user)
    logger.info(
        "Master time off deleted: master_id=%s id=%s by user_id=%s",
        master_id,
        time_off_id,
        current_user.id,
    )


__all__ = ["router"]
