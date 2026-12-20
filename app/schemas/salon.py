"""Схемы салона.

ОБНОВЛЕНО 20.12.2026 (Фаза 1 MVP): добавлен город (``city_id`` + вложенный
``city``) — первый шаг каталога у клиента. Часовой пояс (IANA) остаётся:
в нём задаётся график мастеров и считаются свободные окна.
"""

from __future__ import annotations

from datetime import datetime
from typing import Optional
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.models.enums import SalonType
from app.schemas.city import CityRead
from app.schemas.user import UserPublic, normalize_phone


def _validate_timezone(value: str) -> str:
    name = value.strip()
    try:
        ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise ValueError(
            "timezone must be a valid IANA name, e.g. 'Europe/Moscow'"
        ) from exc
    return name


class SalonBase(BaseModel):
    name: str = Field(..., min_length=1, max_length=255)
    address: Optional[str] = Field(default=None, max_length=500)
    phone: Optional[str] = Field(default=None, max_length=20)
    type: SalonType
    timezone: str = Field(default="Europe/Moscow", max_length=64)
    # Город: обязателен для новых салонов на уровне UI; в API допускаем None,
    # чтобы не ломать существующие записи и тесты.
    city_id: Optional[int] = Field(default=None, ge=1)

    @field_validator("name")
    @classmethod
    def _strip_name(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("name must not be blank")
        return v

    @field_validator("address")
    @classmethod
    def _strip_address(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return v
        v = v.strip()
        return v or None

    @field_validator("phone")
    @classmethod
    def _check_phone(cls, v: Optional[str]) -> Optional[str]:
        return None if v is None else normalize_phone(v)

    @field_validator("timezone")
    @classmethod
    def _check_timezone(cls, v: str) -> str:
        return _validate_timezone(v)


class SalonCreate(SalonBase):
    model_config = ConfigDict(extra="forbid")


class SalonUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: Optional[str] = Field(default=None, min_length=1, max_length=255)
    address: Optional[str] = Field(default=None, max_length=500)
    phone: Optional[str] = Field(default=None, max_length=20)
    type: Optional[SalonType] = None
    is_active: Optional[bool] = None
    timezone: Optional[str] = Field(default=None, max_length=64)
    city_id: Optional[int] = Field(default=None, ge=1)

    @field_validator("name")
    @classmethod
    def _strip_name(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return v
        v = v.strip()
        if not v:
            raise ValueError("name must not be blank")
        return v

    @field_validator("phone")
    @classmethod
    def _check_phone(cls, v: Optional[str]) -> Optional[str]:
        return None if v is None else normalize_phone(v)

    @field_validator("timezone")
    @classmethod
    def _check_timezone(cls, v: Optional[str]) -> Optional[str]:
        return None if v is None else _validate_timezone(v)


class SalonRead(SalonBase):
    model_config = ConfigDict(from_attributes=True)

    id: int
    owner_id: int
    is_active: bool
    created_at: datetime
    updated_at: datetime

    owner: UserPublic
    city: Optional[CityRead] = None


__all__ = ["SalonBase", "SalonCreate", "SalonRead", "SalonUpdate"]
