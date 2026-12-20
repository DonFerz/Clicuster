"""Рабочий график сотрудника: недельные часы, перерывы и отпуска.

ОБНОВЛЕНО 20.12.2026 (рефакторинг «один аккаунт + права»): таблицы
переименованы из ``master_*`` в ``staff_*`` и ссылаются на ``salon_staff``
вместо удалённой ``masters``. Смысл прежний:

  * ``staff_working_hours`` — часы по дням недели (0 = понедельник ... 6);
  * ``staff_breaks`` — перерывы внутри рабочего дня;
  * ``staff_time_off`` — разовые отсутствия (отпуск, больничный).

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
    from .staff import SalonStaff


class StaffWorkingHours(Base, TimestampMixin):
    """Рабочие часы сотрудника на конкретный день недели.

    Одна строка на день недели: за это отвечает unique(staff_id, weekday).
    Отсутствие строки = выходной.
    """

    __tablename__ = "staff_working_hours"
    __table_args__ = (
        UniqueConstraint(
            "staff_id",
            "weekday",
            name="uq_staff_working_hours_staff_weekday",
        ),
        CheckConstraint(
            "weekday >= 0 AND weekday <= 6",
            name="ck_staff_working_hours_weekday",
        ),
        CheckConstraint(
            "start_time < end_time",
            name="ck_staff_working_hours_order",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    staff_id: Mapped[int] = mapped_column(
        ForeignKey("salon_staff.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    weekday: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    start_time: Mapped[time] = mapped_column(Time, nullable=False)
    end_time: Mapped[time] = mapped_column(Time, nullable=False)

    staff: Mapped["SalonStaff"] = relationship(back_populates="working_hours")


class StaffBreak(Base, TimestampMixin):
    """Перерыв в рабочем дне сотрудника (обед, кофе-брейк)."""

    __tablename__ = "staff_breaks"
    __table_args__ = (
        Index("ix_staff_breaks_staff_weekday", "staff_id", "weekday"),
        CheckConstraint(
            "weekday >= 0 AND weekday <= 6",
            name="ck_staff_breaks_weekday",
        ),
        CheckConstraint(
            "start_time < end_time",
            name="ck_staff_breaks_order",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    staff_id: Mapped[int] = mapped_column(
        ForeignKey("salon_staff.id", ondelete="CASCADE"),
        nullable=False,
    )
    weekday: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    start_time: Mapped[time] = mapped_column(Time, nullable=False)
    end_time: Mapped[time] = mapped_column(Time, nullable=False)

    staff: Mapped["SalonStaff"] = relationship(back_populates="breaks")


class StaffTimeOff(Base, TimestampMixin):
    """Разовое отсутствие сотрудника: отпуск, больничный, личные дела."""

    __tablename__ = "staff_time_off"
    __table_args__ = (
        Index("ix_staff_time_off_staff_from", "staff_id", "date_from"),
        CheckConstraint(
            "date_from < date_to",
            name="ck_staff_time_off_order",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    staff_id: Mapped[int] = mapped_column(
        ForeignKey("salon_staff.id", ondelete="CASCADE"),
        nullable=False,
    )
    date_from: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    date_to: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    reason: Mapped[str | None] = mapped_column(String(255), nullable=True)

    staff: Mapped["SalonStaff"] = relationship(back_populates="time_off")
