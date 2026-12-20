"""Сотрудник салона (связь «пользователь ↔ салон» с ролью внутри салона).

ДОБАВЛЕНО 20.12.2026 (Фаза 1 MVP): в интерфейсе сотрудника нужен человек,
который видит расписание всех мастеров точки, клиентов с телефонами и
управляет графиком. Раньше такой роли не было: ``client`` записывался,
``master`` видел только себя, ``admin`` — супер-админ платформы.

Один пользователь может работать в нескольких салонах — поэтому связь
многие-ко-многим с ролью (``StaffPosition``) в каждой точке.
"""

from typing import TYPE_CHECKING

from sqlalchemy import (
    Boolean,
    Enum,
    ForeignKey,
    Index,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.enums import StaffPosition
from app.models.mixins import TimestampMixin

from .base import Base

if TYPE_CHECKING:
    from .salon import Salon
    from .user import User


class SalonStaff(Base, TimestampMixin):
    """Членство пользователя в салоне с ролью.

    ``unique(user_id, salon_id)`` — один человек не может быть дважды
    сотрудником одного салона; роль меняется через PATCH.
    """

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
    position: Mapped[StaffPosition] = mapped_column(
        Enum(StaffPosition, values_callable=lambda x: [e.value for e in x]),
        default=StaffPosition.ADMIN,
        nullable=False,
    )
    # Уволенный сотрудник остаётся в истории, но теряет доступ.
    is_active: Mapped[bool] = mapped_column(
        Boolean, default=True, server_default="true", nullable=False
    )

    user: Mapped["User"] = relationship(back_populates="staff_memberships")
    salon: Mapped["Salon"] = relationship(back_populates="staff")
