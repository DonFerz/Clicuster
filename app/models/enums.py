"""Перечисления домена.

ОБНОВЛЕНО 20.12.2026 (Фаза 1 MVP, веб-приложение):
  • ``UserRole.STAFF`` — тип учётной записи сотрудника заведения
    (администратор/управляющий), у которого нет профиля мастера;
  • ``StaffPosition`` — роль сотрудника ВНУТРИ конкретного салона
    (owner / admin / master). Хранится в таблице ``salon_staff``;
  • ``RecordStatus.NO_SHOW`` — клиент не пришёл. Нужен для сетки
    расписания (красный цвет) и аналитики неявок.

Важно: ``UserRole`` описывает тип аккаунта, а ``StaffPosition`` — права
внутри салона. Один и тот же человек может быть владельцем одного салона
и мастером в другом.
"""

import enum


class UserRole(str, enum.Enum):
    ADMIN = "admin"
    CLIENT = "client"
    MASTER = "master"
    # ДОБАВЛЕНО 20.12.2026: сотрудник без профиля мастера (администратор
    # заведения). Права внутри салона определяет StaffPosition.
    STAFF = "staff"


class SalonType(str, enum.Enum):
    BARBERSHOP = "barbershop"
    BEAUTY_SALON = "beauty_salon"
    HAIRDRESSER = "hairdresser"


class MasterPosition(str, enum.Enum):
    MASTER = "master"
    TOP_MASTER = "top_master"


class StaffPosition(str, enum.Enum):
    """Роль сотрудника внутри салона (таблица ``salon_staff``).

    * ``OWNER`` — владелец: полный доступ, аналитика, управление персоналом;
    * ``ADMIN`` — администратор: расширенные права, видит все записи всех
      мастеров точки, управляет расписанием и услугами, но без аналитики
      и без управления владельцем;
    * ``MASTER`` — мастер: видит и меняет только свои записи.
    """

    OWNER = "owner"
    ADMIN = "admin"
    MASTER = "master"


class RecordStatus(str, enum.Enum):
    PENDING = "pending"
    CONFIRMED = "confirmed"
    COMPLETED = "completed"
    CANCELLED = "cancelled"
    # ДОБАВЛЕНО 20.12.2026: неявка клиента (отдельно от отмены — влияет
    # на аналитику и на «чёрный список» в будущем).
    NO_SHOW = "no_show"
