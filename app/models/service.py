"""Услуга салона.

ОБНОВЛЕНО 20.12.2026 (рефакторинг «один аккаунт + права»): связь
«исполнитель ↔ услуга» теперь через ``staff_services`` (сотрудник), а не
``master_services`` (удалённая таблица ``masters``).
"""

from typing import TYPE_CHECKING

from sqlalchemy import Boolean, ForeignKey, Integer, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.mixins import TimestampMixin

from .base import Base

if TYPE_CHECKING:
    from .appointment import Appointment
    from .salon import Salon
    from .staff import SalonStaff


class Service(Base, TimestampMixin):
    __tablename__ = "services"

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    salon_id: Mapped[int] = mapped_column(
        ForeignKey("salons.id"), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str] = mapped_column(String(500), nullable=True)
    duration_minutes: Mapped[int] = mapped_column(
        Integer, nullable=False)  # длительность в минутах
    # цена в копейках/центах (целое число)
    price: Mapped[int] = mapped_column(Integer, nullable=False)
    # Скрытие услуги без удаления: история записей сохраняется.
    is_active: Mapped[bool] = mapped_column(
        Boolean, default=True, nullable=False)

    # Связи
    salon: Mapped["Salon"] = relationship(back_populates="services")
    staff: Mapped[list["SalonStaff"]] = relationship(
        secondary="staff_services",
        back_populates="services",
    )
    appointments: Mapped[list["Appointment"]
                         ] = relationship(back_populates="service")
