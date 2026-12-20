"""Схемы рабочего графика мастера и свободных окон.

ДОБАВЛЕНО 26.11.2026 (доведение до MVP): график, перерывы, отпуска и ответ
GET /appointments/slots. Время в графике — локальное для салона и без
таймзоны; абсолютные моменты (отпуска, слоты) — timezone-aware.
"""

from __future__ import annotations

from datetime import date, datetime, time
from typing import Optional

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
)


def _require_local_time(value: time, field_name: str) -> time:
    """Время графика задаётся в часах салона, без смещения."""
    if value.tzinfo is not None:
        raise ValueError(
            f"{field_name} must be a local time without timezone "
            "(the salon timezone is applied automatically)"
        )
    return value


class BreakItem(BaseModel):
    """Перерыв внутри рабочего дня."""

    model_config = ConfigDict(extra="forbid")

    start_time: time
    end_time: time

    @field_validator("start_time", "end_time")
    @classmethod
    def _local_time(cls, v: time) -> time:
        return _require_local_time(v, "break time")

    @model_validator(mode="after")
    def _check_order(self) -> "BreakItem":
        if self.end_time <= self.start_time:
            raise ValueError("break end_time must be later than start_time")
        return self


class WorkingHoursItem(BaseModel):
    """Рабочий день: день недели + часы + перерывы."""

    model_config = ConfigDict(extra="forbid")

    weekday: int = Field(
        ...,
        ge=0,
        le=6,
        description="0 = понедельник ... 6 = воскресенье",
    )
    start_time: time
    end_time: time
    breaks: list[BreakItem] = Field(default_factory=list, max_length=10)

    @field_validator("start_time", "end_time")
    @classmethod
    def _local_time(cls, v: time) -> time:
        return _require_local_time(v, "working hours")

    @model_validator(mode="after")
    def _check_consistency(self) -> "WorkingHoursItem":
        if self.end_time <= self.start_time:
            raise ValueError("end_time must be later than start_time")

        previous_end: time | None = None
        for brk in self.breaks:
            if brk.start_time < self.start_time or brk.end_time > self.end_time:
                raise ValueError(
                    "break must be inside working hours"
                )
            if previous_end is not None and brk.start_time < previous_end:
                raise ValueError("breaks must not overlap")
            previous_end = brk.end_time
        return self


class ScheduleUpdate(BaseModel):
    """Полная замена недельного графика.

    Пустой список = у мастера нет рабочих дней (записаться нельзя).
    """

    model_config = ConfigDict(extra="forbid")

    items: list[WorkingHoursItem] = Field(default_factory=list, max_length=7)

    @model_validator(mode="after")
    def _unique_weekdays(self) -> "ScheduleUpdate":
        weekdays = [item.weekday for item in self.items]
        if len(weekdays) != len(set(weekdays)):
            raise ValueError("each weekday may appear only once")
        return self


class ScheduleRead(BaseModel):
    """Ответ GET /masters/{id}/schedule (id — сотрудник-исполнитель)."""

    staff_id: int
    timezone: str
    items: list[WorkingHoursItem]


class TimeOffCreate(BaseModel):
    """Отпуск/больничный/личное отсутствие."""

    model_config = ConfigDict(extra="forbid")

    date_from: AwareDatetime
    date_to: AwareDatetime
    reason: Optional[str] = Field(default=None, max_length=255)

    @model_validator(mode="after")
    def _check_order(self) -> "TimeOffCreate":
        if self.date_to <= self.date_from:
            raise ValueError("date_to must be later than date_from")
        if self.reason is not None:
            self.reason = self.reason.strip() or None
        return self


class TimeOffRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    staff_id: int
    date_from: datetime
    date_to: datetime
    reason: Optional[str]
    created_at: datetime


class SlotRead(BaseModel):
    """Одно свободное окно."""

    start_time: AwareDatetime
    end_time: AwareDatetime


class SlotsResponse(BaseModel):
    """Ответ GET /appointments/slots."""

    staff_id: int
    service_id: int
    timezone: str
    duration_minutes: int
    date_from: date
    date_to: date
    slots: list[SlotRead]


class AvailabilitySlot(BaseModel):
    """Слот салона: время + кто из мастеров свободен.

    ДОБАВЛЕНО 20.12.2026 (Фаза 1 MVP): режим «на удобное время — не важно
    к кому». Клиент видит время, а мастеров выбирает из списка свободных.
    """

    start_time: AwareDatetime
    end_time: AwareDatetime
    staff_ids: list[int]


class SalonAvailabilityResponse(BaseModel):
    """Ответ GET /salons/{id}/availability."""

    salon_id: int
    service_id: int
    timezone: str
    duration_minutes: int
    date_from: date
    date_to: date
    slots: list[AvailabilitySlot]


__all__ = [
    "AvailabilitySlot",
    "BreakItem",
    "SalonAvailabilityResponse",
    "ScheduleRead",
    "ScheduleUpdate",
    "SlotRead",
    "SlotsResponse",
    "TimeOffCreate",
    "TimeOffRead",
    "WorkingHoursItem",
]
