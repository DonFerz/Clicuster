from typing import TYPE_CHECKING

from sqlalchemy import Enum, Integer, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.mixins import TimestampMixin

from .base import Base
from .enums import UserRole

if TYPE_CHECKING:
    from .appointment import Appointment
    from .master import Master
    from .salon import Salon
    from .staff import SalonStaff


class User(Base, TimestampMixin):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    full_name: Mapped[str] = mapped_column(String(255), nullable=False)
    phone: Mapped[str] = mapped_column(String(20), nullable=False)
    email: Mapped[str] = mapped_column(
        String(255), unique=True, index=True, nullable=False)
    hashed_password: Mapped[str] = mapped_column(String(255), nullable=False)
    role: Mapped[UserRole] = mapped_column(
        Enum(UserRole, values_callable=lambda x: [e.value for e in x]),
        default=UserRole.CLIENT,
        nullable=False,
    )
    is_active: Mapped[bool] = mapped_column(default=True, nullable=False)

    # ── Добавлено 26.11.2026 ──
    # token_version попадает в JWT claim "ver". Смена пароля, выход из всех
    # сессий и блокировка увеличивают его — старые токены сразу перестают
    # работать (отзыв токенов без хранения blacklist).
    token_version: Mapped[int] = mapped_column(
        Integer, default=0, server_default="0", nullable=False
    )
    # Telegram chat_id: если задан и включены уведомления — напоминания
    # дублируются в Telegram.
    telegram_chat_id: Mapped[str | None] = mapped_column(
        String(64), nullable=True
    )

    salons: Mapped[list["Salon"]] = relationship(
        back_populates="owner", cascade="all, delete-orphan")
    appointments: Mapped[list["Appointment"]
                         ] = relationship(back_populates="client")
    master_profile: Mapped["Master"] = relationship(
        back_populates="user", uselist=False)
    # ── Добавлено 20.12.2026 (Фаза 1 MVP) ──
    # Членство в салонах: владелец/администратор/мастер. Один пользователь
    # может работать в нескольких точках — поэтому список.
    staff_memberships: Mapped[list["SalonStaff"]] = relationship(
        back_populates="user", cascade="all, delete-orphan")
