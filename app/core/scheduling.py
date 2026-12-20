"""Рабочий график мастера и расчёт свободных окон.

ДОБАВЛЕНО 26.11.2026 (доведение до MVP): раньше записаться можно было на любое
время суток — «графика» в системе не существовало. Теперь:

  * график задаётся по дням недели в часовом поясе салона (Salon.timezone);
  * перерывы вычитаются из рабочего дня, отпуска/больничные — из календаря;
  * свободные окна считаются с шагом SLOT_STEP_MINUTES и учитывают уже
    существующие записи, минимальный запас до начала и горизонт бронирования;
  * создание/перенос записи проверяются по графику (ensure_bookable), поэтому
    обойти слоты через прямой POST /appointments нельзя.

Все моменты времени на выходе — в UTC (timezone-aware), как и в БД.
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.core.exceptions import NotFoundError, PermissionDeniedError, ValidationError
from app.crud.appointment import list_master_appointments_between
from app.crud.master import get_master_with_services, get_masters_for_service
from app.crud.salon import get_salon
from app.crud.schedule import (
    create_time_off,
    delete_time_off,
    get_breaks,
    get_time_off_item,
    get_working_hours,
    replace_schedule,
)
from app.crud.schedule import (
    list_time_off as crud_list_time_off,
)
from app.crud.service import get_service
from app.models.enums import StaffPosition
from app.models.master import Master
from app.models.salon import Salon
from app.models.schedule import MasterBreak, MasterWorkingHours
from app.models.service import Service
from app.models.user import User
from app.schemas.schedule import (
    AvailabilitySlot,
    BreakItem,
    SalonAvailabilityResponse,
    ScheduleRead,
    ScheduleUpdate,
    SlotRead,
    SlotsResponse,
    TimeOffCreate,
    TimeOffRead,
    WorkingHoursItem,
)
from app.utils.timezone import utcnow

_WEEKDAY_NAMES = (
    "Monday", "Tuesday", "Wednesday", "Thursday",
    "Friday", "Saturday", "Sunday",
)


# ─────────── Публичные проверки ───────────

def salon_tz(salon: Salon) -> ZoneInfo:
    """Часовой пояс салона.

    Значение проверяется схемой при создании/обновлении, но в БД могло
    попасть из старой версии — на этот случай откатываемся на UTC.
    """
    try:
        return ZoneInfo(salon.timezone)
    except Exception:  # noqa: BLE001 — некорректная зона не должна ронять API
        return ZoneInfo("UTC")


def can_manage_master(master: Master, salon: Salon, user: User) -> bool:
    """График меняет владелец салона, сам мастер или админ платформы.

    Синхронная проверка без учёта ``salon_staff``: используется как быстрый
    путь. Полная проверка (с администратором точки) — в
    ``ensure_can_manage_schedule``.
    """
    from app.core.appointments import can_manage_salon, is_master_of

    return can_manage_salon(salon, user) or is_master_of(master, user)


async def ensure_can_manage_schedule(
    database: AsyncSession,
    master: Master,
    salon: Salon,
    user: User,
) -> None:
    """График меняет владелец, администратор точки, сам мастер или админ.

    ОБНОВЛЕНО 20.12.2026: добавлены администраторы салона (``salon_staff``
    с позицией admin) — по макету они управляют расписанием мастеров.
    """
    from app.core.permissions import get_salon_role

    if can_manage_master(master, salon, user):
        return

    role = await get_salon_role(database, user, salon)
    if role in (StaffPosition.OWNER, StaffPosition.ADMIN):
        return

    raise PermissionDeniedError(
        "Only salon owner, salon admin, the master himself, or platform "
        "admin can change this schedule"
    )


# ─────────── Вспомогательные расчёты ───────────

def _local_to_utc(day: date, value: time, tz: ZoneInfo) -> datetime:
    """Локальное время салона → UTC."""
    return datetime.combine(day, value, tzinfo=tz).astimezone(timezone.utc)


def _overlaps(
    a_start: datetime,
    a_end: datetime,
    b_start: datetime,
    b_end: datetime,
) -> bool:
    """Полуоткрытые интервалы [start, end)."""
    return a_start < b_end and b_start < a_end


def _subtract_breaks(
    windows: list[tuple[datetime, datetime]],
    breaks: list[tuple[datetime, datetime]],
) -> list[tuple[datetime, datetime]]:
    """Вычитает перерывы из рабочих окон."""
    result = windows
    for brk_start, brk_end in breaks:
        next_result: list[tuple[datetime, datetime]] = []
        for win_start, win_end in result:
            if not _overlaps(win_start, win_end, brk_start, brk_end):
                next_result.append((win_start, win_end))
                continue
            if win_start < brk_start:
                next_result.append((win_start, brk_start))
            if brk_end < win_end:
                next_result.append((brk_end, win_end))
        result = next_result
    return result


def _day_windows(
    day: date,
    tz: ZoneInfo,
    hours: MasterWorkingHours,
    breaks: list[MasterBreak],
) -> list[tuple[datetime, datetime]]:
    """Рабочие окна дня в UTC с учётом перерывов."""
    start = _local_to_utc(day, hours.start_time, tz)
    end = _local_to_utc(day, hours.end_time, tz)
    if end <= start:
        return []

    breaks_utc = [
        (
            _local_to_utc(day, brk.start_time, tz),
            _local_to_utc(day, brk.end_time, tz),
        )
        for brk in breaks
        if brk.weekday == hours.weekday
    ]
    return _subtract_breaks([(start, end)], breaks_utc)


def _slot_grid(
    windows: list[tuple[datetime, datetime]],
    duration: timedelta,
    step: timedelta,
) -> list[tuple[datetime, datetime]]:
    """Раскладывает рабочие окна на слоты с шагом step."""
    slots: list[tuple[datetime, datetime]] = []
    for win_start, win_end in windows:
        candidate = win_start
        while candidate + duration <= win_end:
            slots.append((candidate, candidate + duration))
            candidate += step
    return slots


# ─────────── Проверка при бронировании ───────────

async def ensure_bookable(
    database: AsyncSession,
    *,
    master: Master,
    salon: Salon,
    start_time: datetime,
    end_time: datetime,
) -> None:
    """Проверяет, что интервал попадает в рабочие часы и не в отпуск.

    Ошибки — 422 с понятным текстом: клиент должен понимать, что не так
    (выходной, перерыв, отпуск), а не получать «мастер недоступен».
    """
    tz = salon_tz(salon)
    local_start = start_time.astimezone(tz)
    local_end = end_time.astimezone(tz)
    if local_start.date() != local_end.date():
        # Запись не должна переходить через полночь: иначе она «выпадает» из
        # сетки слотов дня и её невозможно корректно показать в календаре.
        raise ValidationError(
            "Appointment must start and end on the same day",
            fields={"start_time": "service is too long for one working day"},
        )

    day = local_start.date()
    weekday = day.weekday()

    hours_by_weekday = {
        item.weekday: item for item in await get_working_hours(database, master.id)
    }
    hours = hours_by_weekday.get(weekday)
    if hours is None:
        raise ValidationError(
            f"Master does not work on {_WEEKDAY_NAMES[weekday]}",
            fields={"start_time": "master has a day off"},
        )

    breaks = [
        brk
        for brk in await get_breaks(database, master.id)
        if brk.weekday == weekday
    ]
    windows = _day_windows(day, tz, hours, breaks)

    if not any(
        win_start <= start_time and end_time <= win_end
        for win_start, win_end in windows
    ):
        raise ValidationError(
            "Appointment is outside the master's working hours",
            fields={
                "start_time": (
                    f"working hours: {hours.start_time:%H:%M}-"
                    f"{hours.end_time:%H:%M} ({salon.timezone}), "
                    "breaks are excluded"
                )
            },
        )

    time_off = await crud_list_time_off(
        database,
        master.id,
        date_from=start_time,
        date_to=end_time,
    )
    if any(
        _overlaps(start_time, end_time, item.date_from, item.date_to)
        for item in time_off
    ):
        raise ValidationError(
            "Master is on time off",
            fields={"start_time": "the master is unavailable at this time"},
        )


# ─────────── Свободные окна ───────────

async def _resolve_master_service(
    database: AsyncSession,
    master_id: int,
    service_id: int,
) -> tuple[Master, Salon, Service]:
    master = await get_master_with_services(database, master_id)
    if master is None:
        raise NotFoundError.by_id("Master", master_id)

    salon = await get_salon(database, master.salon_id)
    if salon is None:
        raise NotFoundError.by_id("Salon", master.salon_id)

    service = await get_service(database, service_id)
    if service is None:
        raise NotFoundError.by_id("Service", service_id)

    if service.salon_id != master.salon_id:
        raise ValidationError(
            "Service belongs to another salon",
            fields={"service_id": "service is not provided in the master's salon"},
        )
    if all(item.id != service.id for item in master.services):
        raise ValidationError(
            "Master does not provide this service",
            fields={"service_id": "master is not linked to this service"},
        )

    return master, salon, service


def validate_date_range(date_from: date, date_to: date) -> None:
    """Проверяет период запроса слотов."""
    if date_to < date_from:
        raise ValidationError(
            "date_to must be on or after date_from",
            fields={"date_to": "invalid period"},
        )
    days = (date_to - date_from).days + 1
    if days > settings.SLOTS_MAX_DAYS:
        raise ValidationError(
            f"Period is too long, maximum is {settings.SLOTS_MAX_DAYS} days",
            fields={"date_to": "shorten the period"},
        )


async def _compute_master_slots(
    database: AsyncSession,
    *,
    master: Master,
    salon: Salon,
    service: Service,
    date_from: date,
    date_to: date,
    now: datetime,
) -> list[tuple[datetime, datetime]]:
    """Свободные интервалы одного мастера под услугу за период.

    Вынесено из ``get_available_slots`` 20.12.2026, чтобы тем же расчётом
    пользовался поиск «на удобное время» (``get_salon_availability``):
    логика не дублируется и не расходится.
    """
    tz = salon_tz(salon)
    earliest = now + timedelta(minutes=settings.BOOKING_MIN_LEAD_MINUTES)
    horizon = now + timedelta(days=settings.BOOKING_HORIZON_DAYS)

    duration = timedelta(minutes=service.duration_minutes)
    step = timedelta(minutes=settings.SLOT_STEP_MINUTES)

    # Один запрос на весь период вместо запроса на каждый день.
    range_start = _local_to_utc(date_from, time.min, tz)
    range_end = _local_to_utc(date_to + timedelta(days=1), time.min, tz)

    hours_by_weekday = {
        item.weekday: item for item in await get_working_hours(database, master.id)
    }
    breaks_by_weekday: dict[int, list[MasterBreak]] = {}
    for brk in await get_breaks(database, master.id):
        breaks_by_weekday.setdefault(brk.weekday, []).append(brk)

    time_off = await crud_list_time_off(
        database,
        master.id,
        date_from=range_start,
        date_to=range_end,
    )
    appointments = await list_master_appointments_between(
        database,
        master_id=master.id,
        start_time=range_start,
        end_time=range_end,
    )

    result: list[tuple[datetime, datetime]] = []
    day = date_from
    one_day = timedelta(days=1)
    while day <= date_to:
        hours = hours_by_weekday.get(day.weekday())
        if hours is not None:
            windows = _day_windows(
                day, tz, hours, breaks_by_weekday.get(day.weekday(), [])
            )
            for slot_start, slot_end in _slot_grid(windows, duration, step):
                if slot_start < earliest or slot_start > horizon:
                    continue
                if any(
                    _overlaps(
                        slot_start, slot_end, item.date_from, item.date_to
                    )
                    for item in time_off
                ):
                    continue
                if any(
                    _overlaps(
                        slot_start,
                        slot_end,
                        appointment.start_time,
                        appointment.end_time,
                    )
                    for appointment in appointments
                ):
                    continue
                result.append((slot_start, slot_end))
        day += one_day

    return result


async def get_available_slots(
    database: AsyncSession,
    *,
    master_id: int,
    service_id: int,
    date_from: date | None = None,
    date_to: date | None = None,
    now: datetime | None = None,
) -> SlotsResponse:
    """Считает свободные окна мастера под конкретную услугу.

    Учитывает: график, перерывы, отпуска, существующие записи, минимальный
    запас до начала (BOOKING_MIN_LEAD_MINUTES) и горизонт бронирования
    (BOOKING_HORIZON_DAYS).

    Если период не задан — возвращаются ближайшие 7 дней начиная с
    сегодняшнего дня в часовом поясе салона.
    """
    master, salon, service = await _resolve_master_service(
        database, master_id, service_id
    )

    if not salon.is_active:
        raise ValidationError("Salon is not active")
    if not master.is_active:
        raise ValidationError("Master is not active")
    if not service.is_active:
        raise ValidationError("Service is not active")

    tz = salon_tz(salon)
    now = now or utcnow()
    if date_from is None:
        date_from = now.astimezone(tz).date()
    if date_to is None:
        date_to = date_from + timedelta(days=6)
    validate_date_range(date_from, date_to)

    slots = await _compute_master_slots(
        database,
        master=master,
        salon=salon,
        service=service,
        date_from=date_from,
        date_to=date_to,
        now=now,
    )

    return SlotsResponse(
        master_id=master.id,
        service_id=service.id,
        timezone=salon.timezone,
        duration_minutes=service.duration_minutes,
        date_from=date_from,
        date_to=date_to,
        slots=[SlotRead(start_time=start, end_time=end) for start, end in slots],
    )


async def get_salon_availability(
    database: AsyncSession,
    *,
    salon_id: int,
    service_id: int,
    date_from: date | None = None,
    date_to: date | None = None,
    now: datetime | None = None,
) -> SalonAvailabilityResponse:
    """Свободные окна салона «по времени»: кто из мастеров свободен.

    ДОБАВЛЕНО 20.12.2026 (Фаза 1 MVP): второй сценарий клиента — «удобное
    время, не важно к кому». Для каждого слота сетки собираются id мастеров,
    у которых этот интервал свободен.

    Мастера без графика или не оказывающие услугу в расчёт не попадают.
    """
    salon = await get_salon(database, salon_id)
    if salon is None:
        raise NotFoundError.by_id("Salon", salon_id)
    if not salon.is_active:
        raise ValidationError("Salon is not active")

    service = await get_service(database, service_id)
    if service is None:
        raise NotFoundError.by_id("Service", service_id)
    if service.salon_id != salon.id:
        raise ValidationError(
            "Service belongs to another salon",
            fields={"service_id": "service is not provided in this salon"},
        )
    if not service.is_active:
        raise ValidationError("Service is not active")

    tz = salon_tz(salon)
    now = now or utcnow()
    if date_from is None:
        date_from = now.astimezone(tz).date()
    if date_to is None:
        date_to = date_from + timedelta(days=6)
    validate_date_range(date_from, date_to)

    masters = await get_masters_for_service(database, salon.id, service.id)

    # start_time -> (end_time, [master_id, ...])
    merged: dict[datetime, tuple[datetime, list[int]]] = {}
    for master in masters:
        slots = await _compute_master_slots(
            database,
            master=master,
            salon=salon,
            service=service,
            date_from=date_from,
            date_to=date_to,
            now=now,
        )
        for start, end in slots:
            if start in merged:
                merged[start][1].append(master.id)
            else:
                merged[start] = (end, [master.id])

    availability = [
        AvailabilitySlot(
            start_time=start,
            end_time=end,
            master_ids=sorted(master_ids),
        )
        for start, (end, master_ids) in sorted(merged.items())
    ]

    return SalonAvailabilityResponse(
        salon_id=salon.id,
        service_id=service.id,
        timezone=salon.timezone,
        duration_minutes=service.duration_minutes,
        date_from=date_from,
        date_to=date_to,
        slots=availability,
    )


# ─────────── Чтение/изменение графика ───────────

def build_schedule_view(
    master: Master,
    salon: Salon,
    hours: list[MasterWorkingHours],
    breaks: list[MasterBreak],
) -> ScheduleRead:
    """Собирает ответ GET /masters/{id}/schedule."""
    breaks_by_weekday: dict[int, list[BreakItem]] = {}
    for brk in breaks:
        breaks_by_weekday.setdefault(brk.weekday, []).append(
            BreakItem(start_time=brk.start_time, end_time=brk.end_time)
        )

    items = [
        WorkingHoursItem(
            weekday=item.weekday,
            start_time=item.start_time,
            end_time=item.end_time,
            breaks=sorted(
                breaks_by_weekday.get(item.weekday, []),
                key=lambda b: b.start_time,
            ),
        )
        for item in hours
    ]
    return ScheduleRead(
        master_id=master.id,
        timezone=salon.timezone,
        items=items,
    )


async def get_schedule(
    database: AsyncSession,
    master_id: int,
) -> ScheduleRead:
    """Возвращает недельный график мастера."""
    master = await get_master_with_services(database, master_id)
    if master is None:
        raise NotFoundError.by_id("Master", master_id)
    salon = await get_salon(database, master.salon_id)
    if salon is None:
        raise NotFoundError.by_id("Salon", master.salon_id)

    hours = list(await get_working_hours(database, master.id))
    breaks = list(await get_breaks(database, master.id))
    return build_schedule_view(master, salon, hours, breaks)


async def update_schedule(
    database: AsyncSession,
    master_id: int,
    user: User,
    data: ScheduleUpdate,
) -> ScheduleRead:
    """Полностью заменяет график мастера (владелец/мастер/админ)."""
    master = await get_master_with_services(database, master_id)
    if master is None:
        raise NotFoundError.by_id("Master", master_id)
    salon = await get_salon(database, master.salon_id)
    if salon is None:
        raise NotFoundError.by_id("Salon", master.salon_id)

    await ensure_can_manage_schedule(database, master, salon, user)
    await replace_schedule(database, master.id, data)

    hours = list(await get_working_hours(database, master.id))
    breaks = list(await get_breaks(database, master.id))
    return build_schedule_view(master, salon, hours, breaks)


async def list_time_off(
    database: AsyncSession,
    master_id: int,
    *,
    date_from: datetime | None = None,
    date_to: datetime | None = None,
) -> list[TimeOffRead]:
    """Список отпусков/отсутствий мастера (публичный)."""
    master = await get_master_with_services(database, master_id)
    if master is None:
        raise NotFoundError.by_id("Master", master_id)
    items = await crud_list_time_off(
        database, master_id, date_from=date_from, date_to=date_to
    )
    return [TimeOffRead.model_validate(item) for item in items]


async def add_time_off(
    database: AsyncSession,
    master_id: int,
    user: User,
    data: TimeOffCreate,
) -> TimeOffRead:
    """Добавляет отсутствие; пересекающиеся записи в этом окне не трогаем,
    но предупреждаем клиента при попытке записаться (ensure_bookable)."""
    master = await get_master_with_services(database, master_id)
    if master is None:
        raise NotFoundError.by_id("Master", master_id)
    salon = await get_salon(database, master.salon_id)
    if salon is None:
        raise NotFoundError.by_id("Salon", master.salon_id)

    await ensure_can_manage_schedule(database, master, salon, user)
    item = await create_time_off(database, master.id, data)
    return TimeOffRead.model_validate(item)


async def remove_time_off(
    database: AsyncSession,
    master_id: int,
    time_off_id: int,
    user: User,
) -> None:
    """Удаляет отпуск/отсутствие."""
    master = await get_master_with_services(database, master_id)
    if master is None:
        raise NotFoundError.by_id("Master", master_id)
    salon = await get_salon(database, master.salon_id)
    if salon is None:
        raise NotFoundError.by_id("Salon", master.salon_id)

    await ensure_can_manage_schedule(database, master, salon, user)
    item = await get_time_off_item(database, master.id, time_off_id)
    if item is None:
        raise NotFoundError.by_id("TimeOff", time_off_id)
    await delete_time_off(database, item)


__all__ = [
    "add_time_off",
    "build_schedule_view",
    "can_manage_master",
    "ensure_bookable",
    "ensure_can_manage_schedule",
    "get_available_slots",
    "get_schedule",
    "list_time_off",
    "remove_time_off",
    "salon_tz",
    "update_schedule",
    "validate_date_range",
]
