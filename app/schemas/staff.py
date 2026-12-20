"""Схемы сотрудников салона.

ОБНОВЛЕНО 21.12.2026 (рефакторинг «один аккаунт + права»):
  • вместо жёсткой роли (``position``) — набор прав ``permissions``;
  • при создании можно передать ``template`` (owner/admin/master) или
    готовый список ``permissions``;
  • ``StaffBrief`` — краткая карточка исполнителя для вложения в запись.
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.models.enums import ALL_PERMISSIONS, PERMISSION_TEMPLATES, UserRole
from app.schemas.user import UserCreate, UserPublic


def _validate_permissions(values: list[str]) -> list[str]:
    unknown = sorted(set(values) - ALL_PERMISSIONS)
    if unknown:
        allowed = ", ".join(sorted(ALL_PERMISSIONS))
        raise ValueError(
            f"Unknown permissions: {', '.join(unknown)}. Allowed: {allowed}"
        )
    return sorted(set(values))


class StaffCreate(UserCreate):
    """Создание сотрудника: учётная запись + членство в салоне."""

    model_config = ConfigDict(extra="forbid")

    salon_id: int = Field(..., ge=1)
    # Шаблон — предустановка прав; применяется, если не передан permissions.
    template: Literal["owner", "admin", "master"] = "admin"
    permissions: Optional[list[str]] = Field(
        default=None,
        description="Явный набор прав; переопределяет template",
    )
    description: Optional[str] = Field(default=None, max_length=500)

    @field_validator("permissions")
    @classmethod
    def _check_permissions(
        cls, v: Optional[list[str]]
    ) -> Optional[list[str]]:
        return None if v is None else _validate_permissions(v)

    def resolved_permissions(self) -> list[str]:
        """Итоговый набор прав: permissions или шаблон."""
        if self.permissions is not None:
            return _validate_permissions(self.permissions)
        return sorted(PERMISSION_TEMPLATES[self.template])


class StaffUpdate(BaseModel):
    """Изменение прав или блокировка сотрудника."""

    model_config = ConfigDict(extra="forbid")

    permissions: Optional[list[str]] = None
    is_active: Optional[bool] = None
    description: Optional[str] = Field(default=None, max_length=500)

    @field_validator("permissions")
    @classmethod
    def _check_permissions(
        cls, v: Optional[list[str]]
    ) -> Optional[list[str]]:
        return None if v is None else _validate_permissions(v)


class StaffUser(BaseModel):
    """Контактные данные сотрудника (видны владельцу/администратору)."""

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
    permissions: list[str]
    description: Optional[str] = None
    is_active: bool
    created_at: datetime
    updated_at: datetime

    user: StaffUser


class StaffBrief(BaseModel):
    """Краткая карточка исполнителя (для вложения в запись)."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    user_id: int
    description: Optional[str] = None
    is_active: bool

    user: UserPublic


class StaffSalonRead(BaseModel):
    """Рабочая точка сотрудника (для выбора после входа)."""

    salon_id: int
    salon_name: str
    address: Optional[str] = None
    city_name: Optional[str] = None
    permissions: list[str]
    is_owner: bool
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
    "StaffBrief",
    "StaffCreate",
    "StaffRead",
    "StaffSalonRead",
    "StaffUpdate",
    "StaffUser",
]
