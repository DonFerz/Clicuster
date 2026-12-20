"""Город (справочник для каталога заведений).

ДОБАВЛЕНО 20.12.2026 (Фаза 1 MVP): клиент первым делом выбирает город,
а салон получает привязку к городу. Для MVP — плоский справочник без
регионов и федеральных округов; расширяется добавлением полей.
"""

from typing import TYPE_CHECKING

from sqlalchemy import Boolean, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.mixins import TimestampMixin

from .base import Base

if TYPE_CHECKING:
    from .salon import Salon


class City(Base, TimestampMixin):
    __tablename__ = "cities"

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    name: Mapped[str] = mapped_column(
        String(120), unique=True, index=True, nullable=False
    )
    # Скрытый город не показывается в выборе, но существующие салоны
    # продолжают работать (не ломаем данные при снятии города с публикации).
    is_active: Mapped[bool] = mapped_column(
        Boolean, default=True, server_default="true", nullable=False
    )

    salons: Mapped[list["Salon"]] = relationship(back_populates="city")
