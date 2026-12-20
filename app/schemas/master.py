"""Схемы исполнителя (сотрудник, оказывающий услуги).

ОБНОВЛЕНО 21.12.2026 (рефакторинг «один аккаунт + права»): отдельной
таблицы ``masters`` больше нет. Публичный путь ``/masters`` сохранён ради
совместимости и означает «исполнители салона» — сотрудники с услугами и
рабочим графиком.

``id`` в этих схемах — ``salon_staff.id``, а не ``masters.id``.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.models.enums import ALL_PERMISSIONS
from app.schemas.staff import StaffBrief
from app.schemas.user import UserCreate


def _validate_permissions(values: list[str]) -> list[str]:
    unknown = sorted(set(values) - ALL_PERMISSIONS)
    if unknown:
        allowed = ", ".join(sorted(ALL_PERMISSIONS))
        raise ValueError(
            f"Unknown permissions: {', '.join(unknown)}. Allowed: {allowed}"
        )
    return sorted(set(values))


class MasterCreate(UserCreate):
    """Создание исполнителя: аккаунт + сотрудник + график по умолчанию."""

    model_config = ConfigDict(extra="forbid")

    salon_id: int = Field(..., ge=1)
    description: Optional[str] = Field(default=None, max_length=500)
    permissions: Optional[list[str]] = Field(
        default=None,
        description="Права исполнителя; по умолчанию — шаблон master",
    )

    @field_validator("permissions")
    @classmethod
    def _check_permissions(
        cls, v: Optional[list[str]]
    ) -> Optional[list[str]]:
        return None if v is None else _validate_permissions(v)


class MasterUpdate(BaseModel):
    """Обновление карточки исполнителя."""

    model_config = ConfigDict(extra="forbid")

    description: Optional[str] = Field(default=None, max_length=500)
    is_active: Optional[bool] = None
    permissions: Optional[list[str]] = None

    @field_validator("permissions")
    @classmethod
    def _check_permissions(
        cls, v: Optional[list[str]]
    ) -> Optional[list[str]]:
        return None if v is None else _validate_permissions(v)


class MasterRead(StaffBrief):
    """Публичная карточка исполнителя."""

    salon_id: int
    created_at: datetime
    updated_at: datetime
    # Услуги, которые оказывает исполнитель (публично).
    service_ids: list[int] = Field(default_factory=list)

    @classmethod
    def from_staff(cls, staff: Any, service_ids: list[int] | None = None) -> "MasterRead":
        """Собирает ответ из ORM-объекта ``salon_staff``."""
        return cls(
            id=staff.id,
            user_id=staff.user_id,
            description=staff.description,
            is_active=staff.is_active,
            user=staff.user,
            salon_id=staff.salon_id,
            created_at=staff.created_at,
            updated_at=staff.updated_at,
            service_ids=service_ids or [],
        )


__all__ = ["MasterCreate", "MasterRead", "MasterUpdate"]
