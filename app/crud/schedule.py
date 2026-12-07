"""CRUD рабочего графика мастера.

ДОБАВЛЕНО 26.11.2026 (доведение до MVP): хранение недельных рабочих часов,
перерывов и разовых отсутствий. Расчёт слотов и проверки — в
app/core/scheduling.py.
"""

from collections.abc import Sequence
from datetime import datetime

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.models.schedule import MasterBreak, MasterTimeOff, MasterWorkingHours
from app.schemas.schedule import ScheduleUpdate, TimeOffCreate


async def seed_default_schedule(
    database: AsyncSession, master_id: int
) -> None:
    """Создаёт график по умолчанию для нового мастера.

    Нужен, чтобы после включения проверки расписания новый мастер сразу мог
    принимать записи: пн–вс, 10:00–20:00 (настройки DEFAULT_WORKDAY_*).
    Коммит делает вызывающий код (create_master).
    """
    for weekday in range(7):
        database.add(
            MasterWorkingHours(
                master_id=master_id,
                weekday=weekday,
                start_time=settings.DEFAULT_WORKDAY_START,
                end_time=settings.DEFAULT_WORKDAY_END,
            )
        )


async def get_working_hours(
    database: AsyncSession, master_id: int
) -> Sequence[MasterWorkingHours]:
    """Недельный график мастера, отсортированный по дню недели."""
    result = await database.execute(
        select(MasterWorkingHours)
        .where(MasterWorkingHours.master_id == master_id)
        .order_by(MasterWorkingHours.weekday)
    )
    return result.scalars().all()


async def get_breaks(
    database: AsyncSession, master_id: int
) -> Sequence[MasterBreak]:
    """Все перерывы мастера, отсортированные по дню и времени."""
    result = await database.execute(
        select(MasterBreak)
        .where(MasterBreak.master_id == master_id)
        .order_by(MasterBreak.weekday, MasterBreak.start_time)
    )
    return result.scalars().all()


async def replace_schedule(
    database: AsyncSession,
    master_id: int,
    data: ScheduleUpdate,
) -> None:
    """Полностью заменяет график и перерывы мастера.

    Замена, а не точечное изменение: клиент присылает весь график целиком,
    поэтому нельзя случайно оставить «висящий» рабочий день.
    """
    try:
        await database.execute(
            delete(MasterBreak).where(MasterBreak.master_id == master_id)
        )
        await database.execute(
            delete(MasterWorkingHours).where(
                MasterWorkingHours.master_id == master_id
            )
        )

        for item in data.items:
            database.add(
                MasterWorkingHours(
                    master_id=master_id,
                    weekday=item.weekday,
                    start_time=item.start_time,
                    end_time=item.end_time,
                )
            )
            for brk in item.breaks:
                database.add(
                    MasterBreak(
                        master_id=master_id,
                        weekday=item.weekday,
                        start_time=brk.start_time,
                        end_time=brk.end_time,
                    )
                )

        await database.commit()
    except Exception:
        await database.rollback()
        raise


async def list_time_off(
    database: AsyncSession,
    master_id: int,
    *,
    date_from: datetime | None = None,
    date_to: datetime | None = None,
) -> Sequence[MasterTimeOff]:
    """Отсутствия мастера, пересекающиеся с интервалом (если задан)."""
    stmt = select(MasterTimeOff).where(MasterTimeOff.master_id == master_id)
    if date_from is not None:
        stmt = stmt.where(MasterTimeOff.date_to > date_from)
    if date_to is not None:
        stmt = stmt.where(MasterTimeOff.date_from < date_to)
    result = await database.execute(
        stmt.order_by(MasterTimeOff.date_from)
    )
    return result.scalars().all()


async def get_time_off_item(
    database: AsyncSession, master_id: int, time_off_id: int
) -> MasterTimeOff | None:
    result = await database.execute(
        select(MasterTimeOff).where(
            MasterTimeOff.id == time_off_id,
            MasterTimeOff.master_id == master_id,
        )
    )
    return result.scalar_one_or_none()


async def create_time_off(
    database: AsyncSession,
    master_id: int,
    data: TimeOffCreate,
) -> MasterTimeOff:
    item = MasterTimeOff(
        master_id=master_id,
        date_from=data.date_from,
        date_to=data.date_to,
        reason=data.reason,
    )
    database.add(item)
    try:
        await database.commit()
    except Exception:
        await database.rollback()
        raise

    await database.refresh(item)
    return item


async def delete_time_off(
    database: AsyncSession, item: MasterTimeOff
) -> None:
    try:
        await database.delete(item)
        await database.commit()
    except Exception:
        await database.rollback()
        raise
