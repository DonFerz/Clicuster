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
    from .master import Master
    from .service import Service
    from .user import User


class Appointment(Base, TimestampMixin):
    """Запись клиента к мастеру.

    Инварианты на уровне БД (обновлено 26.11.2026):
      * ``end_time > start_time`` — CHECK-ограничение;
      * запись одного мастера не может пересекаться с другой активной
        (EXCLUDE по tstzrange, отменённые записи не учитываются) —
        это последняя линия защиты от двойного бронирования;
      * ``reminder_sent_at`` — отметка об отправленном напоминании,
        чтобы воркер не отправлял его повторно;
      * внешние ключи без ON DELETE CASCADE: удаление клиента/мастера/услуги
        с историей записей возвращает 409, а не стирает историю.
    """

    __tablename__ = "appointments"
    __table_args__ = (
        CheckConstraint("end_time > start_time", name="ck_appointments_time_order"),
        Index("ix_appointments_master_start", "master_id", "start_time"),
        Index("ix_appointments_client_start", "client_id", "start_time"),
        # Индекс под выборку «кому пора отправить напоминание».
        Index("ix_appointments_reminder_due", "reminder_sent_at", "start_time"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    client_id: Mapped[int] = mapped_column(
        ForeignKey("users.id"), nullable=False)
    master_id: Mapped[int] = mapped_column(
        ForeignKey("masters.id"), nullable=False)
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
    # ── Добавлено 20.12.2026 (Фаза 1 MVP) ──
    # Признак оплаты. В макете сотрудника оплаченные записи подсвечиваются
    # оранжевым. Это не статус (запись может быть оплачена и отменена),
    # поэтому отдельный флаг; полноценные платежи появятся позже.
    is_paid: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="false", nullable=False
    )
    # Когда напоминание клиенту фактически отправлено. NULL = ещё не
    # отправляли; job-напоминаний выбирает только такие записи, поэтому
    # повторных писем не будет даже при частом запуске воркера.
    reminder_sent_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    client: Mapped["User"] = relationship(back_populates="appointments")
    master: Mapped["Master"] = relationship(back_populates="appointments")
    service: Mapped["Service"] = relationship(back_populates="appointments")
