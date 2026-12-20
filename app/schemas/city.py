"""Схемы города.

ДОБАВЛЕНО 20.12.2026 (Фаза 1 MVP): справочник для первого шага каталога.
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict


class CityRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    is_active: bool


__all__ = ["CityRead"]
