from typing import TYPE_CHECKING

from sqlalchemy import Enum, ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.mixins import TimestampMixin

from .base import Base
from .enums import SalonType

if TYPE_CHECKING:
    from .city import City
    from .master import Master
    from .service import Service
    from .staff import SalonStaff
    from .user import User


class Salon(Base, TimestampMixin):
    __tablename__ = "salons"

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    address: Mapped[str] = mapped_column(String(255), nullable=True)
    phone: Mapped[str] = mapped_column(String(20), nullable=True)
    type: Mapped[SalonType] = mapped_column(
        Enum(SalonType, values_callable=lambda x: [e.value for e in x]),
        nullable=False,
    )
    # Индекс по owner_id: список «мои салоны» фильтруется по владельцу.
    owner_id: Mapped[int] = mapped_column(
        ForeignKey("users.id"), nullable=False, index=True)
    is_active: Mapped[bool] = mapped_column(default=True, nullable=False)
    # ── Добавлено 26.11.2026 ──
    # Часовой пояс салона (IANA). Рабочий график мастера задаётся в этом
    # поясе, а в БД все моменты времени хранятся в UTC: без этого поля
    # «работаю с 10:00» означало бы 10:00 UTC, то есть 13:00 по Москве.
    timezone: Mapped[str] = mapped_column(
        String(64), default="Europe/Moscow", server_default="Europe/Moscow",
        nullable=False,
    )
    # ── Добавлено 20.12.2026 (Фаза 1 MVP) ──
    # Город: клиент выбирает город первым шагом каталога. Nullable, чтобы
    # миграция не ломала существующие салоны; при редактировании заведение
    # указывает город обязательно (проверяется в схеме).
    city_id: Mapped[int | None] = mapped_column(
        ForeignKey("cities.id", ondelete="SET NULL"), nullable=True, index=True
    )

    owner: Mapped["User"] = relationship(back_populates="salons")
    city: Mapped["City | None"] = relationship(back_populates="salons")
    masters: Mapped[list["Master"]] = relationship(
        back_populates="salon", cascade="all, delete-orphan")
    services: Mapped[list["Service"]] = relationship(
        back_populates="salon", cascade="all, delete-orphan")
    # Сотрудники точки (владелец/администраторы/мастера).
    staff: Mapped[list["SalonStaff"]] = relationship(
        back_populates="salon", cascade="all, delete-orphan")
