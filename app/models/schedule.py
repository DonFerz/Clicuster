"""Рабочий график мастера: недельные рабочие часы, перерывы и отпуска.

ДОБАВЛЕНО 26.11.2026 (доведение до MVP):
  • master_working_hours — повторяющееся расписание по дням недели
    (0 = понедельник ... 6 = воскресенье) в часовом поясе салона;
  • master_breaks — перерывы внутри рабочего дня (обед и т.п.);
  • master_time_off — разовые отсутствия: отпуск, больничный, личные дела.

Без этих таблиц запись можно было оформить на любое время суток, а «свободные
окна» не из чего было считать. Проверка бронирования и расчёт слотов живут в
app/core/scheduling.py.

Времена в working_hours/breaks — локальные для салона (Salon.timezone),
в time_off — абсолютные моменты (timestamptz, UTC).
"""

from datetime import datetime, time
from typing import TYPE_CHECKING

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    SmallInteger,
    String,
    Time,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.mixins import TimestampMixin

from .base import Base

if TYPE_CHECKING:
    from .master import Master


class MasterWorkingHours(Base, TimestampMixin):
    """Рабочие часы мастера на конкретный день недели.

    Одна строка на день недели: за это отвечает unique(master_id, weekday).
    Отсутствие строки = выходной (например, мастер не работает по воскресеньям).
    """

    __tablename__ = "master_working_hours"
    __table_args__ = (
        UniqueConstraint(
            "master_id",
            "weekday",
            name="uq_master_working_hours_master_weekday",
        ),
        CheckConstraint(
            "weekday >= 0 AND weekday <= 6",
            name="ck_master_working_hours_weekday",
        ),
        CheckConstraint(
            "start_time < end_time",
            name="ck_master_working_hours_order",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    master_id: Mapped[int] = mapped_column(
        ForeignKey("masters.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    weekday: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    start_time: Mapped[time] = mapped_column(Time, nullable=False)
    end_time: Mapped[time] = mapped_column(Time, nullable=False)

    master: Mapped["Master"] = relationship(back_populates="working_hours")


class MasterBreak(Base, TimestampMixin):
    """Перерыв в рабочем дне мастера (обед, кофе-брейк).

    Привязан к дню недели, а не к конкретной дате, — перерывы повторяются
    каждую неделю. На отпуск/разовые отсутствия есть MasterTimeOff.
    """

    __tablename__ = "master_breaks"
    __table_args__ = (
        Index("ix_master_breaks_master_weekday", "master_id", "weekday"),
        CheckConstraint(
            "weekday >= 0 AND weekday <= 6",
            name="ck_master_breaks_weekday",
        ),
        CheckConstraint(
            "start_time < end_time",
            name="ck_master_breaks_order",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    master_id: Mapped[int] = mapped_column(
        ForeignKey("masters.id", ondelete="CASCADE"),
        nullable=False,
    )
    weekday: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    start_time: Mapped[time] = mapped_column(Time, nullable=False)
    end_time: Mapped[time] = mapped_column(Time, nullable=False)

    master: Mapped["Master"] = relationship(back_populates="breaks")


class MasterTimeOff(Base, TimestampMixin):
    """Разовое отсутствие мастера: отпуск, больничный, личные дела.

    Интервал абсолютный (UTC), поэтому «отпуск с 1 по 10 декабря» работает
    независимо от перехода на летнее время.
    """

    __tablename__ = "master_time_off"
    __table_args__ = (
        Index("ix_master_time_off_master_from", "master_id", "date_from"),
        CheckConstraint(
            "date_from < date_to",
            name="ck_master_time_off_order",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    master_id: Mapped[int] = mapped_column(
        ForeignKey("masters.id", ondelete="CASCADE"),
        nullable=False,
    )
    date_from: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    date_to: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    reason: Mapped[str | None] = mapped_column(String(255), nullable=True)

    master: Mapped["Master"] = relationship(back_populates="time_off")
