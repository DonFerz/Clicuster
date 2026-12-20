# План рефакторинга: один аккаунт + права вместо ролей

> Утверждено 20.12.2026 (модель планирования). Этот документ — спецификация
> для модели-реализатора. Ниже — целевая модель, миграция, API и порядок работ.
>
> ✅ **ВЫПОЛНЕНО 21.12.2026** — миграция `d4f2b8c6a1e9`, 116 тестов.
> Итоги: [`ОТЧЁТ_О_РЕФАКТОРИНГЕ.md`](../ОТЧЁТ_О_РЕФАКТОРИНГЕ.md).

---

## 0. Решения (сводка)

| # | Вопрос | Решение |
|---|---|---|
| 1 | Аккаунт | `UserRole` = `client` \| `staff` \| `admin` (убрать `MASTER`) |
| 2 | Права | набор прав (массив/JSON) на `salon_staff` |
| 3 | Владелец | оставить `salons.owner_id` (один владелец, полный набор прав) |
| 4 | Исполнитель | **слить `masters` в `salon_staff`** (таблицу `masters` удалить) |
| 5 | Кто исполнитель | сотрудник, у которого есть ≥1 услуга + график (без флага `is_executor`) |
| 6 | Категория мастера | убрать `MasterPosition` (топ-мастер не нужен на MVP) |
| 7 | Публичное API | оставить путь `/masters` (список исполнителей), внутри — `salon_staff` |
| 8 | График | два права: `schedule.own` (свой) и `schedule.all` (все) |
| 9 | Мультисалон | снимается сам: `masters` нет, сотрудник работает в нескольких салонах через несколько `salon_staff` |

---

## 1. Целевая модель данных

### 1.1 `users` (не меняется структурно)

- `role`: `client` / `staff` / `admin`. Значение `master` переносится в `staff`.

### 1.2 `salon_staff` — единственная сущность «человек ↔ салон»

```text
salon_staff
├── id
├── user_id        → users.id
├── salon_id       → salons.id
├── is_active      bool
├── permissions    JSON/массив строк (новое)  ← заменяет position
├── description    str|null (перенесено из masters)
├── services       many-to-many через staff_services
├── working_hours / breaks / time_off   (FK теперь на salon_staff.id)
└── appointments   (appointments.staff_id → salon_staff.id)
```

Удаляются:

- таблица `masters`
- таблица `master_services` → заменяется на `staff_services`
- enum `StaffPosition` (owner/admin/master)
- enum `MasterPosition` (master/top_master)
- колонка `salon_staff.position`

### 1.3 `appointments`

- `master_id` → **`staff_id`**, FK → `salon_staff.id`.
- Остальное (`client_id`, `service_id`, `start/end`, `status`, `is_paid`,
  `reminder_sent_at`) без изменений.

### 1.4 Связь «исполнитель ↔ услуга»

`staff_services(staff_id → salon_staff.id, service_id → services.id)`,
PK `(staff_id, service_id)`.

### 1.5 График

`master_working_hours`, `master_breaks`, `master_time_off` → переименовать
`staff_*`, FK `master_id` → `staff_id` → `salon_staff.id`.

---

## 2. Каталог прав

| Код | Что разрешает |
|---|---|
| `appointments.view_all` | видеть записи всех исполнителей точки (иначе только свои) |
| `appointments.manage` | создавать / переносить / менять статус / удалять записи |
| `appointments.mark_paid` | отмечать оплату |
| `clients.view` | клиенты с телефонами |
| `schedule.own` | редактировать свой график |
| `schedule.all` | редактировать графики всех исполнителей |
| `services.manage` | услуги салона |
| `staff.manage` | персонал и выдача прав |
| `analytics.view` | аналитика |
| `salon.manage` | настройки салона |
| `salon.delete` | удаление салона |

Права хранятся как массив строк (Postgres `jsonb` или `text[]`). Константы —
в `app/models/enums.py` (или новом `app/core/permission_catalog.py`).

### Шаблоны (предустановки при создании сотрудника)

| Шаблон | Набор прав |
|---|---|
| `owner` | все 11 |
| `admin` | все, кроме `staff.manage`, `analytics.view`, `salon.delete` |
| `master` | `schedule.own` (свои записи видит всегда как исполнитель) |

Владелец после создания может выдать/забрать любое право через
`PATCH /staff/{id}`.

### Определение «исполнителя»

`salon_staff` является исполнителем, если у него есть ≥1 строка в
`staff_services` и `is_active=true`. Отдельного флага нет.

---

## 3. Слой прав — `app/core/permissions.py`

Переписать с ролей на права:

```python
def is_platform_admin(user) -> bool

async def get_salon_permissions(db, user, salon: Salon | int) -> set[str] | None
    # None — нет доступа; set — права. Владелец (owner_id) и платформенный
    # админ получают полный набор (константа ALL_PERMISSIONS).

async def require_permission(db, user, salon, *perms: str) -> set[str]
    # 403 при отсутствии нужного права.

def has_permission(perms: set[str] | None, *need: str) -> bool
```

Роутеры используют `require_permission(db, user, salon, "appointments.manage")`
вместо `require_salon_role(...)`. Хелперы вида `can_view_all_appointments(role)`
заменяются на `has_permission(perms, "appointments.view_all")`.

Правило «свои записи» (исполнитель/клиент) остаётся на уровне бизнес-логики:
если нет `appointments.view_all`, выборка ограничивается
`staff_id = своё` или `client_id = своё`.

---

## 4. Изменения API

| Было | Стало | Комментарий |
|---|---|---|
| `GET /masters?salon_id=` | `GET /masters?salon_id=` | путь тот же, внутри — список исполнителей (`salon_staff` с услугами) |
| `POST /masters` | `POST /masters` | создаёт `User(role=staff)` + членство + услуги + график по умолчанию |
| `GET /masters/{id}` | `GET /masters/{id}` | `id` — теперь `salon_staff.id` исполнителя |
| `PATCH /masters/{id}` | `PATCH /masters/{id}` | обновляет `description`, активность |
| `DELETE /masters/{id}` | `DELETE /masters/{id}` | удаляет членство/услуги/график |
| `/masters/{id}/schedule` | `/masters/{id}/schedule` | `master_id` = `staff_id` |
| `/masters/{id}/time-off` | `/masters/{id}/time-off` | то же |
| `/masters/{id}/services/{sid}` | `/masters/{id}/services/{sid}` | привязка услуг к `staff_services` |
| `GET /appointments/slots?master_id=` | `?staff_id=` | поле переименовано |
| `POST /appointments {master_id}` | `{staff_id}` | поле переименовано |
| `GET /salons/{id}/availability` | без изменений пути | `master_ids` → `staff_ids` |
| `GET /staff` | `GET /staff?salon_id=` | ответ без `position`, с `permissions` |
| `POST /staff` | `POST /staff` | вместо `position` — `permissions` или `template` |
| `PATCH /staff/{id}` | `PATCH /staff/{id}` | меняет `permissions`, `is_active` |

Поле `master_id` в запросах/ответах **переименовывается в `staff_id`** —
фронтенда ещё нет (Фаза 0 не начата), так что обратная совместимость по
этому имени не требуется. Пути `/masters` сохраняем как есть.

---

## 5. Миграция

Одна ревизия (после `c3a91d5e7f20`). Порядок важен из-за FK:

1. `salon_staff` + `permissions` (jsonb, default `[]`), + `description`.
2. Backfill прав из `position`:
   - `owner` → полный набор;
   - `admin` → всё кроме `staff.manage`/`analytics.view`/`salon.delete`;
   - `master` → `["schedule.own"]`.
3. Создать `staff_services`; скопировать из `master_services`, мапя
   `master_id` → `salon_staff.id` по `(masters.user_id, masters.salon_id)`.
4. Перекеить график: `master_working_hours/breaks/time_off.master_id` →
   `staff_id` (тот же маппинг).
5. `appointments`: добавить `staff_id`, заполнить маппингом, затем сделать
   NOT NULL и удалить `master_id`.
6. `users.role`: `UPDATE users SET role='staff' WHERE role='master'`.
7. Удалить `masters`, `master_services`, enum `staffposition`,
   enum `masterposition` (значение `master` в `userrole` не удаляется —
   PostgreSQL не умеет drop enum value; оно остаётся в типе, но не
   используется).

> `ALTER TYPE ... ADD/DROP VALUE` в PostgreSQL: drop невозможен без
> пересоздания типа. Для `userrole` оставляем мёртвое значение `master`;
> для `staffposition`/`masterposition` — `DROP TYPE` (таблицы уже удалены).

---

## 6. Затрагиваемые модули (порядок реализации)

1. `app/models/enums.py` — `UserRole` без `MASTER`, константы прав, удалить
   `StaffPosition`/`MasterPosition`.
2. `app/models/staff.py` — `permissions`, `description`, связи services/
   schedule/appointments. Удалить `app/models/master.py`.
3. `app/models/service.py` — `staff_services` вместо `master_services`.
4. `app/models/schedule.py` — FK → `staff`.
5. `app/models/appointment.py` — `staff_id`.
6. `app/models/__init__.py` — экспорт.
7. Миграция (см. §5).
8. `app/crud/staff.py` — CRUD прав, список исполнителей, привязка услуг.
9. `app/crud/master.py` — удалить/переписать в crud исполнителей.
10. `app/crud/schedule.py` — key by staff.
11. `app/crud/appointment.py` — `staff_id`, видимость через права.
12. `app/crud/salon.py` — владелец = полный набор прав.
13. `app/core/permissions.py` — переписать (см. §3).
14. `app/core/appointments.py`, `app/core/scheduling.py`,
    `app/core/analytics.py` — rekey на staff.
15. `app/api/masters.py` — исполнители поверх `salon_staff`.
16. `app/api/staff.py` — права в create/update.
17. `app/api/appointments.py` — `staff_id`.
18. `app/api/salons.py` — availability с `staff_ids`.
19. `app/schemas/*` — `staff_id`, `permissions`, убрать `position`.
20. `app/tests/*` — обновить фикстуры и тесты; добавить тесты на выдачу/
    отзыв прав.
21. `README.md`, `structure.txt`, `docs/ARCHITECTURE.md`.

---

## 7. Критерии готовности

- `pytest` — зелёный (обновлённый набор).
- `ruff check app alembic scripts` и `mypy app` — чистые.
- `alembic upgrade head` на чистой и на существующей БД проходит без ошибок.
- Существующие данные корректно переносятся (владелец → полные права,
  администратор → расширенные, мастер → `schedule.own`).
- Владелец может выдать/отозвать любое право сотруднику через API.
- Бронь работает: клиент записывается к исполнителю, исполнитель видит свои
  записи, администратор — все, владелец — всё + аналитика.
