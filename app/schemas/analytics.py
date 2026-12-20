"""Схемы аналитики заведения.

ДОБАВЛЕНО 20.12.2026 (Фаза 1 MVP): владельцу нужна сводка по точке —
сколько записей, выручка, неявки, загрузка мастеров. Полноценный дашборд
с графиками появится позже; здесь — данные для него.
"""

from __future__ import annotations

from datetime import date

from pydantic import BaseModel, Field


class MasterLoad(BaseModel):
    """Загрузка одного мастера за период."""

    master_id: int
    master_name: str
    appointments: int
    revenue: int


class AnalyticsSummary(BaseModel):
    """Сводка по салону за период."""

    salon_id: int
    date_from: date
    date_to: date

    appointments_total: int
    pending: int
    confirmed: int
    completed: int
    cancelled: int
    no_show: int

    # Выручка в копейках: сумма цен услуг завершённых записей.
    revenue: int = Field(description="Выручка в копейках")

    unique_clients: int
    new_clients: int

    load_by_master: list[MasterLoad]


__all__ = ["AnalyticsSummary", "MasterLoad"]
