"""Перечисления домена и каталог прав.

ОБНОВЛЕНО 20.12.2026 (рефакторинг «один аккаунт + права»):
  • ``UserRole`` — только тип аккаунта: ``client`` / ``staff`` / ``admin``.
    Значения ``master`` больше нет: исполнитель — это сотрудник с услугами
    и графиком, а не отдельный тип аккаунта;
  • ``StaffPosition`` и ``MasterPosition`` удалены: роль внутри салона
    заменена набором прав (``Permission``);
  • ``Permission`` — каталог функций, которые владелец выдаёт и забирает
    сотруднику индивидуально;
  • ``PERMISSION_TEMPLATES`` — предустановки owner/admin/master для
    быстрого создания сотрудника (дальше права можно менять точечно).

Права хранятся в ``salon_staff.permissions`` (JSON-массив строк).
"""

import enum


class UserRole(str, enum.Enum):
    """Тип учётной записи.

    * ``CLIENT`` — клиент платформы (может владеть салоном);
    * ``STAFF`` — сотрудник заведения (владелец, администратор, мастер);
    * ``ADMIN`` — администратор платформы Clicuster.
    """

    ADMIN = "admin"
    CLIENT = "client"
    STAFF = "staff"


class SalonType(str, enum.Enum):
    BARBERSHOP = "barbershop"
    BEAUTY_SALON = "beauty_salon"
    HAIRDRESSER = "hairdresser"


class RecordStatus(str, enum.Enum):
    PENDING = "pending"
    CONFIRMED = "confirmed"
    COMPLETED = "completed"
    CANCELLED = "cancelled"
    NO_SHOW = "no_show"


class Permission(str, enum.Enum):
    """Функции, которые владелец может выдать сотруднику.

    Коды намеренно в формате ``domain.action``: их видно в API и в UI,
    а добавление нового права не требует миграции БД.
    """

    # Записи
    APPOINTMENTS_VIEW_ALL = "appointments.view_all"
    APPOINTMENTS_MANAGE = "appointments.manage"
    APPOINTMENTS_MARK_PAID = "appointments.mark_paid"

    # Клиенты
    CLIENTS_VIEW = "clients.view"

    # Рабочий график
    SCHEDULE_OWN = "schedule.own"
    SCHEDULE_ALL = "schedule.all"

    # Услуги и персонал
    SERVICES_MANAGE = "services.manage"
    STAFF_MANAGE = "staff.manage"

    # Салон
    ANALYTICS_VIEW = "analytics.view"
    SALON_MANAGE = "salon.manage"
    SALON_DELETE = "salon.delete"


#: Полный набор прав (владелец и администратор платформы).
ALL_PERMISSIONS: frozenset[str] = frozenset(p.value for p in Permission)

#: Предустановки при создании сотрудника.
#: Владелец может изменить набор сразу после создания.
PERMISSION_TEMPLATES: dict[str, frozenset[str]] = {
    # Полный доступ: персонал, аналитика, удаление салона.
    "owner": ALL_PERMISSIONS,
    # Администратор точки: всё, кроме управления персоналом,
    # аналитики и удаления салона.
    "admin": ALL_PERMISSIONS
    - {
        Permission.STAFF_MANAGE.value,
        Permission.ANALYTICS_VIEW.value,
        Permission.SALON_DELETE.value,
    },
    # Мастер: свой график и клиенты (только свои — без view_all).
    # Свои записи он видит всегда как исполнитель: это правило
    # бизнес-логики, а не отдельное право.
    "master": frozenset(
        {
            Permission.SCHEDULE_OWN.value,
            Permission.CLIENTS_VIEW.value,
        }
    ),
}

#: Права, которые нельзя выдавать через шаблон «master» по умолчанию,
#: но можно выдать вручную (например, мастеру доверили услуги).
TEMPLATE_NAMES: tuple[str, ...] = tuple(PERMISSION_TEMPLATES)


def normalize_permissions(
    values: list[str] | tuple[str, ...] | frozenset[str] | None,
) -> list[str]:
    """Приводит набор прав к отсортированному списку без дублей."""
    if not values:
        return []
    return sorted({str(value) for value in values})


def template_permissions(template: str) -> list[str]:
    """Права по имени шаблона (owner/admin/master)."""
    try:
        return normalize_permissions(PERMISSION_TEMPLATES[template])
    except KeyError as exc:
        allowed = ", ".join(TEMPLATE_NAMES)
        raise ValueError(
            f"Unknown permission template {template!r}; allowed: {allowed}"
        ) from exc
