"""Схемы сотрудников салона.

ДОБАВЛЕНО 20.12.2026 (Фаза 1 MVP): управление персоналом точки и выбор
рабочей точки после входа.

Роли (``StaffPosition``):
  * owner  — владелец: полный доступ + аналитика + управление персоналом;
  * admin  — администратор: все записи всех мастеров точки, расписание,
             услуги; без аналитики и без управления владельцем;
  * master — мастер: только свои записи.
"""

from __future__ import annotations

from datetime import datetime
from typing import Optional

from pydantic import BaseModel, ConfigDict, Field

from app.models.enums import StaffPosition, UserRole
from app.schemas.user import UserCreate


class StaffCreate(UserCreate):
    """Создание сотрудника: учётная запись + членство в салоне.

    Пароль задаёт владелец; сотрудник меняет его после первого входа.
    """

    model_config = ConfigDict(extra="forbid")

    salon_id: int = Field(..., ge=1)
    position: StaffPosition = StaffPosition.ADMIN


class StaffUpdate(BaseModel):
    """Изменение роли или блокировка сотрудника."""

    model_config = ConfigDict(extra="forbid")

    position: Optional[StaffPosition] = None
    is_active: Optional[bool] = None


class StaffUser(BaseModel):
    """Контактные данные сотрудника — видны владельцу/администратору точки."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    full_name: str
    email: str
    phone: str
    role: UserRole
    is_active: bool


class StaffRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    user_id: int
    salon_id: int
    position: StaffPosition
    is_active: bool
    created_at: datetime
    updated_at: datetime

    user: StaffUser


class StaffSalonRead(BaseModel):
    """Рабочая точка сотрудника (для выбора после входа)."""

    salon_id: int
    salon_name: str
    address: Optional[str] = None
    city_name: Optional[str] = None
    position: StaffPosition
    is_active: bool


class SalonClientRead(BaseModel):
    """Клиент салона в списке сотрудника."""

    id: int
    full_name: str
    phone: str
    email: str
    visits: int
    last_visit_at: Optional[datetime] = None


__all__ = [
    "SalonClientRead",
    "StaffCreate",
    "StaffRead",
    "StaffSalonRead",
    "StaffUpdate",
    "StaffUser",
]
