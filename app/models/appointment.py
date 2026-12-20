"""Запись клиента к сотруднику салона.

ОБНОВЛЕНО 20.12.2026 (рефакторинг «один аккаунт + права»): ``master_id``
заменён на ``staff_id`` (FK → ``salon_staff.id``). Таблица ``masters``
удалена, исполнитель — это сотрудник с услугами и графиком.

Инварианты на уровне БД:
  * ``end_time > start_time`` — CHECK-ограничение;
  * записи одного сотрудника не пересекаются (EXCLUDE по tstzrange,
    отменённые не учитываются) — защита от двойного бронирования;
  * ``reminder_sent_at`` — отметка об отправленном напоминании;
  * внешние ключи без ON DELETE CASCADE: удаление клиента/сотрудника/услуги
    с историей возвращает 409, а не стирает историю.
"""

from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    Enum,
    ForeignKey,
    Index,
    String,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.enums import RecordStatus
from app.models.mixins import TimestampMixin

from .base import Base

if TYPE_CHECKING:
    from .service import Service
    from .staff import SalonStaff
    from .user import User


class Appointment(Base, TimestampMixin):
    __tablename__ = "appointments"
    __table_args__ = (
        CheckConstraint("end_time > start_time", name="ck_appointments_time_order"),
        Index("ix_appointments_staff_start", "staff_id", "start_time"),
        Index("ix_appointments_client_start", "client_id", "start_time"),
        Index("ix_appointments_reminder_due", "reminder_sent_at", "start_time"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    client_id: Mapped[int] = mapped_column(
        ForeignKey("users.id"), nullable=False)
    staff_id: Mapped[int] = mapped_column(
        ForeignKey("salon_staff.id"), nullable=False)
    service_id: Mapped[int] = mapped_column(
        ForeignKey("services.id"), nullable=False)
    start_time: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False)
    end_time: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False)
    status: Mapped[RecordStatus] = mapped_column(
        Enum(RecordStatus, values_callable=lambda x: [e.value for e in x]),
        default=RecordStatus.PENDING,
        nullable=False,
    )
    comment: Mapped[str] = mapped_column(String(500), nullable=True)
    # Признак оплаты: не статус (запись может быть оплачена и отменена),
    # поэтому отдельный флаг. Ставит сотрудник с правом mark_paid.
    is_paid: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="false", nullable=False
    )
    # Когда напоминание клиенту фактически отправлено (NULL — ещё нет).
    reminder_sent_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    client: Mapped["User"] = relationship(back_populates="appointments")
    staff: Mapped["SalonStaff"] = relationship(back_populates="appointments")
    service: Mapped["Service"] = relationship(back_populates="appointments")
