"""HTTP-роутер исполнителей (сотрудники, оказывающие услуги).

ОБНОВЛЕНО 21.12.2026 (рефакторинг «один аккаунт + права»):
  • таблицы ``masters`` больше нет; «исполнитель» — сотрудник салона
    (``salon_staff``) с услугами и рабочим графиком;
  • путь ``/masters`` сохранён для совместимости (фронтенд/интеграции);
  • ``id`` в путях — ``salon_staff.id``;
  • права: создание/изменение/удаление исполнителя — ``staff.manage``,
    привязка услуг — ``services.manage``, график — ``schedule.own`` /
    ``schedule.all``.

Эндпоинты:
  GET    /masters?salon_id=                 — исполнители салона (публично)
  GET    /masters/{id}                      — карточка исполнителя
  POST   /masters                           — создать исполнителя
  PATCH  /masters/{id}                      — описание/активность/права
  DELETE /masters/{id}                      — убрать исполнителя
  GET/PUT /masters/{id}/schedule            — график
  GET/POST /masters/{id}/time-off           — отпуска
  DELETE /masters/{id}/time-off/{off_id}    — удалить отпуск
  POST/DELETE /masters/{id}/services/{sid}  — привязка услуг
"""

import logging
from typing import Annotated

from fastapi import APIRouter, Path, Query, Response, status
from pydantic import AwareDatetime
from sqlalchemy.exc import IntegrityError

from app.core.exceptions import ConflictError, NotFoundError
from app.core.permissions import require_permission
from app.core.scheduling import (
    add_time_off,
    get_schedule,
    list_time_off,
    remove_time_off,
    update_schedule,
)
from app.crud.salon import get_salon
from app.crud.service import get_service
from app.crud.staff import (
    add_service_to_staff,
    count_executors,
    get_executor,
    get_staff_with_services,
    remove_service_from_staff,
)
from app.crud.staff import (
    create_executor as create_executor_crud,
)
from app.crud.staff import (
    delete_staff as delete_executor_crud,
)
from app.crud.staff import (
    list_executors as list_executors_crud,
)
from app.crud.staff import (
    update_staff as update_executor_crud,
)
from app.dependencies import (
    CurrentUser,
    DbSession,
    PaginationDep,
)
from app.models.enums import Permission
from app.models.salon import Salon
from app.models.staff import SalonStaff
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

ExecutorId = Annotated[
    int,
    Path(ge=1, description="Идентификатор исполнителя (salon_staff.id)"),
]
ServiceId = Annotated[
    int,
    Path(ge=1, description="Идентификатор услуги"),
]


async def _get_salon_or_404(db: DbSession, salon_id: int) -> Salon:
    salon = await get_salon(db, salon_id)
    if salon is None:
        raise NotFoundError.by_id("Salon", salon_id)
    return salon


async def _get_executor_or_404(db: DbSession, staff_id: int) -> SalonStaff:
    staff = await get_executor(db, staff_id)
    if staff is None:
        raise NotFoundError.by_id("Executor", staff_id)
    return staff


def _to_read(staff: SalonStaff) -> MasterRead:
    return MasterRead.from_staff(
        staff, service_ids=[service.id for service in staff.services]
    )


# ─────────── Публичные: список и один ───────────

@router.get(
    "",
    response_model=list[MasterRead],
    summary="Исполнители салона",
)
async def list_executors(
    db: DbSession,
    pagination: PaginationDep,
    response: Response,
    salon_id: Annotated[
        int, Query(ge=1, description="Салон (обязателен)")
    ],
    include_inactive: Annotated[
        bool, Query(description="Показывать неактивных исполнителей")
    ] = False,
) -> list[MasterRead]:
    """Публичный список исполнителей салона.

    Исполнитель — сотрудник с хотя бы одной услугой. Именно на него
    записываются клиенты и по нему строится календарь.
    """
    active_filter = None if include_inactive else True
    executors = await list_executors_crud(
        db,
        salon_id=salon_id,
        skip=pagination.skip,
        limit=pagination.limit,
        is_active=active_filter,
    )
    response.headers["X-Total-Count"] = str(
        await count_executors(db, salon_id, is_active=active_filter)
    )
    return [_to_read(staff) for staff in executors]


@router.get(
    "/{staff_id}",
    response_model=MasterRead,
    summary="Исполнитель по id",
)
async def get_executor_by_id(
    staff_id: ExecutorId,
    db: DbSession,
) -> MasterRead:
    """Публичная карточка исполнителя."""
    return _to_read(await _get_executor_or_404(db, staff_id))


# ─────────── Создание ───────────

@router.post(
    "",
    response_model=MasterRead,
    status_code=status.HTTP_201_CREATED,
    summary="Создать исполнителя (staff.manage)",
)
async def create_executor(
    data: MasterCreate,
    db: DbSession,
    current_user: CurrentUser,
) -> MasterRead:
    """Создаёт аккаунт сотрудника + членство + график по умолчанию.

    Услуги привязываются отдельно (``POST /masters/{id}/services/{sid}``):
    до привязки услуги сотрудник не считается исполнителем и не появляется
    в публичном списке.
    """
    salon = await _get_salon_or_404(db, data.salon_id)
    await require_permission(db, current_user, salon, Permission.STAFF_MANAGE)
    if not salon.is_active:
        raise ConflictError("Cannot add an executor to an inactive salon")

    # actor_id фиксируем заранее: после rollback ORM-объект просрочен.
    actor_id = current_user.id
    try:
        staff = await create_executor_crud(db, data)
    except IntegrityError as exc:
        msg = str(exc.orig).lower()
        logger.warning(
            "Executor create IntegrityError: %s (by user_id=%s)",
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
        raise

    logger.info(
        "Executor created: staff_id=%s user_id=%s salon_id=%s by=%s",
        staff.id,
        staff.user_id,
        staff.salon_id,
        current_user.id,
    )
    fresh = await get_staff_with_services(db, staff.id)
    assert fresh is not None
    return _to_read(fresh)


# ─────────── Обновление ───────────

@router.patch(
    "/{staff_id}",
    response_model=MasterRead,
    summary="Обновить исполнителя (staff.manage)",
)
async def update_executor(
    staff_id: ExecutorId,
    data: MasterUpdate,
    db: DbSession,
    current_user: CurrentUser,
) -> MasterRead:
    """Меняет описание, активность и права исполнителя."""
    staff = await _get_executor_or_404(db, staff_id)
    salon = await _get_salon_or_404(db, staff.salon_id)
    await require_permission(db, current_user, salon, Permission.STAFF_MANAGE)

    updated = await update_executor_crud(db, staff, data)
    fresh = await get_staff_with_services(db, updated.id)
    assert fresh is not None
    logger.info(
        "Executor updated: staff_id=%s by=%s", staff_id, current_user.id
    )
    return _to_read(fresh)


# ─────────── Удаление ───────────

@router.delete(
    "/{staff_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_model=None,
    summary="Удалить исполнителя (staff.manage)",
)
async def delete_executor(
    staff_id: ExecutorId,
    db: DbSession,
    current_user: CurrentUser,
) -> None:
    """Удаляет членство сотрудника. Учётная запись User остаётся."""
    staff = await _get_executor_or_404(db, staff_id)
    salon = await _get_salon_or_404(db, staff.salon_id)
    await require_permission(db, current_user, salon, Permission.STAFF_MANAGE)
    if salon.owner_id == staff.user_id:
        raise ConflictError("Cannot delete the salon owner")

    try:
        await delete_executor_crud(db, staff)
    except IntegrityError:
        raise ConflictError(
            "Cannot delete executor: they have related appointments. "
            "Deactivate instead."
        ) from None

    logger.info("Executor deleted: staff_id=%s by=%s", staff_id, current_user.id)


# ─────────── Услуги исполнителя ───────────

@router.post(
    "/{staff_id}/services/{service_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_model=None,
    summary="Добавить услугу исполнителю (services.manage)",
)
async def attach_service(
    staff_id: ExecutorId,
    service_id: ServiceId,
    db: DbSession,
    current_user: CurrentUser,
) -> None:
    """Привязывает услугу. Услуга должна быть из того же салона."""
    staff = await get_staff_with_services(db, staff_id)
    if staff is None:
        raise NotFoundError.by_id("Executor", staff_id)

    service = await get_service(db, service_id)
    if service is None:
        raise NotFoundError.by_id("Service", service_id)

    if service.salon_id != staff.salon_id:
        raise ConflictError("Service belongs to a different salon")

    salon = await _get_salon_or_404(db, staff.salon_id)
    await require_permission(db, current_user, salon, Permission.SERVICES_MANAGE)

    await add_service_to_staff(db, staff, service)
    logger.info(
        "Service attached: staff_id=%s service_id=%s by=%s",
        staff_id,
        service_id,
        current_user.id,
    )


@router.delete(
    "/{staff_id}/services/{service_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_model=None,
    summary="Убрать услугу у исполнителя (services.manage)",
)
async def detach_service(
    staff_id: ExecutorId,
    service_id: ServiceId,
    db: DbSession,
    current_user: CurrentUser,
) -> None:
    """Убирает привязку услуги. Идемпотентно."""
    staff = await get_staff_with_services(db, staff_id)
    if staff is None:
        raise NotFoundError.by_id("Executor", staff_id)

    service = await get_service(db, service_id)
    if service is None:
        raise NotFoundError.by_id("Service", service_id)

    salon = await _get_salon_or_404(db, staff.salon_id)
    await require_permission(db, current_user, salon, Permission.SERVICES_MANAGE)

    await remove_service_from_staff(db, staff, service)
    logger.info(
        "Service detached: staff_id=%s service_id=%s by=%s",
        staff_id,
        service_id,
        current_user.id,
    )


# ─────────── Рабочий график ───────────

@router.get(
    "/{staff_id}/schedule",
    response_model=ScheduleRead,
    summary="Рабочий график исполнителя (публичный)",
)
async def read_schedule(
    staff_id: ExecutorId,
    db: DbSession,
) -> ScheduleRead:
    """Недельный график и перерывы. Время — локальное для салона."""
    return await get_schedule(db, staff_id)


@router.put(
    "/{staff_id}/schedule",
    response_model=ScheduleRead,
    summary="Заменить график (schedule.own / schedule.all)",
)
async def replace_schedule(
    staff_id: ExecutorId,
    data: ScheduleUpdate,
    db: DbSession,
    current_user: CurrentUser,
) -> ScheduleRead:
    """Полная замена графика и перерывов.

    Свой график меняет сотрудник с правом ``schedule.own``; график любого
    исполнителя — сотрудник с ``schedule.all`` (владелец/администратор).
    """
    schedule = await update_schedule(db, staff_id, current_user, data)
    logger.info(
        "Schedule replaced: staff_id=%s days=%s by=%s",
        staff_id,
        len(data.items),
        current_user.id,
    )
    return schedule


# ─────────── Отпуска ───────────

@router.get(
    "/{staff_id}/time-off",
    response_model=list[TimeOffRead],
    summary="Отпуска и отсутствия исполнителя",
)
async def read_time_off(
    staff_id: ExecutorId,
    db: DbSession,
    date_from: Annotated[
        AwareDatetime | None, Query(description="Начало периода фильтра")
    ] = None,
    date_to: Annotated[
        AwareDatetime | None, Query(description="Конец периода фильтра")
    ] = None,
) -> list[TimeOffRead]:
    """Список отпусков/больничных/личных отсутствий."""
    return await list_time_off(db, staff_id, date_from=date_from, date_to=date_to)


@router.post(
    "/{staff_id}/time-off",
    response_model=TimeOffRead,
    status_code=status.HTTP_201_CREATED,
    summary="Добавить отсутствие (schedule.own / schedule.all)",
)
async def create_time_off(
    staff_id: ExecutorId,
    data: TimeOffCreate,
    db: DbSession,
    current_user: CurrentUser,
) -> TimeOffRead:
    """В интервал отсутствия новые записи создать нельзя."""
    item = await add_time_off(db, staff_id, current_user, data)
    logger.info(
        "Time off created: staff_id=%s id=%s by=%s",
        staff_id,
        item.id,
        current_user.id,
    )
    return item


@router.delete(
    "/{staff_id}/time-off/{time_off_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_model=None,
    summary="Удалить отсутствие (schedule.own / schedule.all)",
)
async def delete_time_off(
    staff_id: ExecutorId,
    time_off_id: Annotated[int, Path(ge=1)],
    db: DbSession,
    current_user: CurrentUser,
) -> None:
    """Удаляет запись об отсутствии."""
    await remove_time_off(db, staff_id, time_off_id, current_user)
    logger.info(
        "Time off deleted: staff_id=%s id=%s by=%s",
        staff_id,
        time_off_id,
        current_user.id,
    )


__all__ = ["router"]
