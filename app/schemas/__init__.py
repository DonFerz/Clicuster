"""Публичный API пакета `app.schemas`.

Здесь собраны все Pydantic-схемы проекта в одном месте.
Импорт из роутеров:

    from app.schemas import UserMe, UserPublic, UserCreate, TokenPair

ОБНОВЛЕНО 20.12.2026 (Фаза 1 MVP): добавлены схемы города, сотрудников
салона и аналитики.
"""

# ─────────── analytics ───────────
from app.schemas.analytics import AnalyticsSummary, StaffLoad

# ─────────── appointment ───────────
from app.schemas.appointment import (
    AppointmentBase,
    AppointmentCreate,
    AppointmentRead,
    AppointmentUpdate,
)

# ─────────── auth ───────────
from app.schemas.auth import (
    RefreshRequest,
    TokenPair,
    TokenPayload,
)

# ─────────── city ───────────
from app.schemas.city import CityRead

# ─────────── master ───────────
from app.schemas.master import (
    MasterCreate,
    MasterRead,
    MasterUpdate,
)

# ─────────── salon ───────────
from app.schemas.salon import (
    SalonBase,
    SalonCreate,
    SalonRead,
    SalonUpdate,
)

# ─────────── schedule ───────────
from app.schemas.schedule import (
    AvailabilitySlot,
    BreakItem,
    SalonAvailabilityResponse,
    ScheduleRead,
    ScheduleUpdate,
    SlotRead,
    SlotsResponse,
    TimeOffCreate,
    TimeOffRead,
    WorkingHoursItem,
)

# ─────────── service ───────────
from app.schemas.service import (
    ServiceBase,
    ServiceCreate,
    ServiceRead,
    ServiceUpdate,
)

# ─────────── staff ───────────
from app.schemas.staff import (
    SalonClientRead,
    StaffBrief,
    StaffCreate,
    StaffRead,
    StaffSalonRead,
    StaffUpdate,
    StaffUser,
)

# ─────────── user ───────────
from app.schemas.user import (
    AppointmentClient,
    PasswordChange,
    UserAdminUpdate,
    UserBase,
    UserCreate,
    UserMe,
    UserPublic,
    UserUpdate,
)

__all__ = [
    # analytics
    "AnalyticsSummary",
    "StaffLoad",
    # appointment
    "AppointmentBase",
    "AppointmentCreate",
    "AppointmentClient",
    "AppointmentRead",
    "AppointmentUpdate",
    # auth
    "RefreshRequest",
    "TokenPair",
    "TokenPayload",
    # city
    "CityRead",
    # master (исполнители)
    "MasterCreate",
    "MasterRead",
    "MasterUpdate",
    # salon
    "SalonBase",
    "SalonCreate",
    "SalonRead",
    "SalonUpdate",
    # schedule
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
    # service
    "ServiceBase",
    "ServiceCreate",
    "ServiceRead",
    "ServiceUpdate",
    # staff
    "SalonClientRead",
    "StaffBrief",
    "StaffCreate",
    "StaffRead",
    "StaffSalonRead",
    "StaffUpdate",
    "StaffUser",
    # user
    "PasswordChange",
    "UserAdminUpdate",
    "UserBase",
    "UserCreate",
    "UserMe",
    "UserPublic",
    "UserUpdate",
]
