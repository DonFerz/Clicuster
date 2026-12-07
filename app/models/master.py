from typing import TYPE_CHECKING

from sqlalchemy import Enum, ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.mixins import TimestampMixin

from .base import Base
from .enums import MasterPosition

if TYPE_CHECKING:
    from .appointment import Appointment
    from .salon import Salon
    from .schedule import MasterBreak, MasterTimeOff, MasterWorkingHours
    from .service import Service
    from .user import User


class Master(Base, TimestampMixin):
    __tablename__ = "masters"

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey(
        "users.id"), unique=True, nullable=False)  # один пользователь - один мастер
    # Индекс по salon_id: выборка «мастера салона» — самый частый фильтр.
    salon_id: Mapped[int] = mapped_column(
        ForeignKey("salons.id"), nullable=False, index=True)
    position: Mapped[MasterPosition] = mapped_column(
        Enum(MasterPosition, values_callable=lambda x: [e.value for e in x]),
        default=MasterPosition.MASTER,
        nullable=False,
    )
    description: Mapped[str] = mapped_column(
        String(500), nullable=True)  # описание мастера
    is_active: Mapped[bool] = mapped_column(default=True, nullable=False)

    # Связи
    user: Mapped["User"] = relationship(back_populates="master_profile")
    salon: Mapped["Salon"] = relationship(back_populates="masters")
    # У мастера могут быть услуги (многие ко многим через промежуточную таблицу)
    services: Mapped[list["Service"]] = relationship(
        secondary="master_services",
        back_populates="masters"
    )
    appointments: Mapped[list["Appointment"]] = relationship(back_populates="master")

    # ── Рабочий график (добавлено 26.11.2026) ──
    # График, перерывы и отпуска удаляются вместе с мастером: они не имеют
    # смысла без него и не являются историей визитов.
    working_hours: Mapped[list["MasterWorkingHours"]] = relationship(
        back_populates="master",
        cascade="all, delete-orphan",
        order_by="MasterWorkingHours.weekday",
    )
    breaks: Mapped[list["MasterBreak"]] = relationship(
        back_populates="master",
        cascade="all, delete-orphan",
        order_by="MasterBreak.weekday",
    )
    time_off: Mapped[list["MasterTimeOff"]] = relationship(
        back_populates="master",
        cascade="all, delete-orphan",
        order_by="MasterTimeOff.date_from",
    )
