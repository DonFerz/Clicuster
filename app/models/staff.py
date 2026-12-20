"""Сотрудник салона — единственная сущность «человек ↔ салон».

ОБНОВЛЕНО 20.12.2026 (рефакторинг «один аккаунт + права»):
  • таблица ``masters`` удалена: исполнитель — это сотрудник салона,
    у которого есть услуги и рабочий график;
  • вместо жёсткой роли (``position``) хранится набор прав
    ``permissions`` — владелец выдаёт и забирает функции индивидуально;
  • сюда же переехали ``description`` (из masters), услуги
    (``staff_services``), график (``staff_working_hours`` / ``staff_breaks``
    / ``staff_time_off``) и записи клиентов.

Один человек может работать в нескольких салонах — это отдельные строки
``salon_staff`` с разными наборами прав.
"""

from typing import TYPE_CHECKING

from sqlalchemy import (
    JSON,
    Boolean,
    Column,
    ForeignKey,
    Index,
    String,
    Table,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.mixins import TimestampMixin

from .base import Base

if TYPE_CHECKING:
    from .appointment import Appointment
    from .salon import Salon
    from .schedule import StaffBreak, StaffTimeOff, StaffWorkingHours
    from .service import Service
    from .user import User


#: Услуги, которые оказывает сотрудник. Заменяет ``master_services``.
staff_services = Table(
    "staff_services",
    Base.metadata,
    Column(
        "staff_id",
        ForeignKey("salon_staff.id", ondelete="CASCADE"),
        primary_key=True,
    ),
    Column(
        "service_id",
        ForeignKey("services.id", ondelete="CASCADE"),
        primary_key=True,
    ),
)


class SalonStaff(Base, TimestampMixin):
    """Членство пользователя в салоне: права, услуги, график, записи."""

    __tablename__ = "salon_staff"
    __table_args__ = (
        UniqueConstraint(
            "user_id", "salon_id", name="uq_salon_staff_user_salon"
        ),
        Index("ix_salon_staff_salon_id", "salon_id"),
        Index("ix_salon_staff_user_id", "user_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    salon_id: Mapped[int] = mapped_column(
        ForeignKey("salons.id", ondelete="CASCADE"), nullable=False
    )
    # Набор прав: список кодов Permission (например ["schedule.own"]).
    # JSON, а не отдельная таблица: владелец меняет набор целиком,
    # а фильтрации по правам в SQL нет — проверка идёт в Python.
    permissions: Mapped[list[str]] = mapped_column(
        JSON, default=list, nullable=False
    )
    description: Mapped[str | None] = mapped_column(String(500), nullable=True)
    # Уволенный сотрудник остаётся в истории, но теряет доступ.
    is_active: Mapped[bool] = mapped_column(
        Boolean, default=True, server_default="true", nullable=False
    )

    user: Mapped["User"] = relationship(back_populates="staff_memberships")
    salon: Mapped["Salon"] = relationship(back_populates="staff")

    services: Mapped[list["Service"]] = relationship(
        secondary=staff_services,
        back_populates="staff",
    )
    working_hours: Mapped[list["StaffWorkingHours"]] = relationship(
        back_populates="staff",
        cascade="all, delete-orphan",
        order_by="StaffWorkingHours.weekday",
    )
    breaks: Mapped[list["StaffBreak"]] = relationship(
        back_populates="staff",
        cascade="all, delete-orphan",
        order_by="StaffBreak.weekday",
    )
    time_off: Mapped[list["StaffTimeOff"]] = relationship(
        back_populates="staff",
        cascade="all, delete-orphan",
        order_by="StaffTimeOff.date_from",
    )
    appointments: Mapped[list["Appointment"]] = relationship(
        back_populates="staff"
    )
