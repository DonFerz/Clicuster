# Clicuster

Лёгкая CRM для онлайн-записи в салоны красоты, барбершопы и студии.
Помогает управлять салонами, мастерами, услугами и расписанием, а клиентам —
записываться онлайн.

[![CI](https://github.com/DonFerz/Clicuster_beta/actions/workflows/ci.yml/badge.svg)](https://github.com/DonFerz/Clicuster_beta/actions/workflows/ci.yml)
[![Python](https://img.shields.io/badge/python-3.11%2B-blue)](https://www.python.org/)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](https://opensource.org/licenses/MIT)
[![Docker](https://img.shields.io/badge/docker-compose-blue)](https://www.docker.com/)

> ⚠️ Проект в разработке, но основная функциональность MVP готова: запись,
> график мастера, свободные окна, напоминания, отзыв токенов, CI.
> Отчёты: [`ОТЧЁТ_О_ПРОВЕРКЕ.md`](ОТЧЁТ_О_ПРОВЕРКЕ.md) (аудит) и
> [`ОТЧЁТ_О_РАБОТЕ_26.11.2026.md`](ОТЧЁТ_О_РАБОТЕ_26.11.2026.md) (MVP).

## ✨ Возможности

- Регистрация и вход по email/паролю, JWT (access + refresh), bcrypt-хеширование
- Роли аккаунта: `admin` (платформа), `client`, `master`, `staff`; права внутри
  салона — `salon_staff.position` (`owner` / `admin` / `master`)
- Каталог: города, поиск по названию/адресу, фильтр по типу заведения
- Салоны: CRUD, публичный каталог только активных салонов
- Услуги: CRUD, цена в копейках, длительность, скрытие без удаления (`is_active`)
- Мастера: CRUD, привязка услуг к мастеру, права владельца/самого мастера
- **Онлайн-запись**: создание/перенос/отмена/завершение, защита от двойной
  записи (проверка в приложении + `EXCLUDE`-ограничение в PostgreSQL)
- Разграничение видимости записей: клиент — свои, мастер — к себе,
  владелец — по своим салонам, админ — все
- **Рабочий график мастера**: дни недели и часы в часовом поясе салона,
  перерывы, отпуска/больничные
- **Свободные окна**: `GET /appointments/slots` — расчёт по графику, перерывам,
  отпускам, существующим записям и горизонту бронирования
- **Напоминания**: email (SMTP) и Telegram за N часов до визита, без
  повторной отправки; фоновый воркер ARQ + Redis
- **Отзыв токенов**: смена пароля, «выйти на всех устройствах» и блокировка
  мгновенно инвалидируют выданные JWT (`token_version`)
- Защита от подбора пароля (rate limit), security-заголовки, единый формат ошибок
- Пагинация (`skip`/`limit`, заголовок `X-Total-Count`)
- Alembic-миграции, Docker-окружение, pytest-тесты, CI (GitHub Actions)

## 🛠 Стек

- **Backend:** Python 3.11+, FastAPI 0.115, Pydantic 2
- **БД:** PostgreSQL 18, SQLAlchemy 2 (async, asyncpg), Alembic
- **Аутентификация:** JWT (python-jose, HS256) + `token_version`, bcrypt
- **Фоновые задачи:** ARQ + Redis
- **Инфраструктура:** Docker, Docker Compose
- **Тесты:** pytest, pytest-asyncio, httpx, покрытие через pytest-cov

## Архитектура

```
app/
├── api/           # HTTP-роутеры (auth, users, salons, services, masters, appointments)
├── core/          # бизнес-логика: auth, security, appointments, rate_limit, exceptions
├── crud/          # запросы к БД (возвращают ORM-объекты, не вызывают другие CRUD)
├── models/        # SQLAlchemy-модели
├── schemas/       # Pydantic-схемы (вход/выход)
├── dependencies/  # Depends: сессия БД, текущий пользователь, пагинация, Redis
├── middleware/    # логирование запросов, security-заголовки
├── utils/         # время, вспомогательные функции
├── tasks/         # фоновые задачи (заглушка воркера)
├── tests/         # pytest-тесты
├── config.py      # настройки (Pydantic Settings)
├── database.py    # async engine + сессии
└── main.py        # точка входа, middleware, обработчики ошибок
```

## 🚀 Быстрый старт

### Через Docker (рекомендуется)

```bash
cp .env.example .env
# отредактируйте .env: SECRET_KEY, POSTGRES_PASSWORD
docker compose up --build -d
```

Миграции применяются автоматически при старте API
(`scripts/docker-entrypoint.sh`). Приложение будет доступно:

- API: <http://localhost:8000>
- Swagger: <http://localhost:8000/docs>
- ReDoc: <http://localhost:8000/redoc>
- Health: <http://localhost:8000/health>, готовность: `/health/ready`

### Локально без Docker

```bash
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt -r requirements-dev.txt

# 1. Создайте БД PostgreSQL (например, clicuster_db)
# 2. Скопируйте .env.example -> .env и укажите доступы
alembic upgrade head
uvicorn app.main:app --reload
```

### Первый администратор

Регистрация через API всегда создаёт `client` — админа нужно создать скриптом:

```bash
python -m scripts.create_admin --email admin@example.com \
    --full-name "Иван Петров" --phone "+79990000000"
# пароль сгенерируется и будет напечатан один раз
```

Демо-данные (салон, услуги, мастер, клиент, запись):

```bash
python -m scripts.seed_demo
```

## ⚙️ Переменные окружения

Полный список с комментариями — в [`.env.example`](.env.example).
Ключевые:

| Переменная | Назначение | По умолчанию |
|---|---|---|
| `APP_ENV` | `local` / `dev` / `prod` | `local` |
| `DEBUG` | подробные логи SQL | `false` |
| `SECRET_KEY` | ключ подписи JWT, **≥ 32 байт** | — (обязательна) |
| `ACCESS_TOKEN_EXPIRE_MINUTES` | время жизни access-токена | `30` |
| `REFRESH_TOKEN_EXPIRE_DAYS` | время жизни refresh-токена | `7` |
| `BCRYPT_ROUNDS` | стоимость bcrypt (4 в тестах, 12 в проде) | `12` |
| `POSTGRES_*` | подключение к БД | `localhost:5432` |
| `CORS_ORIGINS` | разрешённые источники (JSON/CSV) | `http://localhost:3000` |
| `ALLOWED_HOSTS` | белый список Host (пусто — выкл.) | — |
| `RATE_LIMIT_ENABLED` | защита от подбора пароля | `true` |
| `BOOKING_HORIZON_DAYS` | на сколько дней вперёд можно записаться | `90` |
| `ENABLE_DOCS` | отдавать `/docs`, `/redoc` | `true` |

Сгенерировать `SECRET_KEY`:

```bash
python -c "import secrets; print(secrets.token_urlsafe(48))"
```

## 🗄 Миграции

```bash
alembic revision --autogenerate -m "add something"
alembic upgrade head
alembic downgrade -1
```

## 📚 API

Базовый префикс — `/api/v1`. Полная документация — Swagger `/docs`.

### Аутентификация

| Метод | Путь | Описание |
|---|---|---|
| `POST` | `/auth/register` | регистрация (всегда роль `client`) |
| `POST` | `/auth/login` | логин (`username` = email, form-data) |
| `POST` | `/auth/refresh` | новая пара токенов по refresh-токену |
| `POST` | `/auth/logout` | выйти на всех устройствах (отзыв всех токенов) |

### Пользователи

| Метод | Путь | Описание |
|---|---|---|
| `GET` | `/users/me` | свой профиль |
| `PATCH` | `/users/me` | обновить имя/email/телефон |
| `POST` | `/users/me/password` | смена пароля |
| `GET` | `/users` | список (только админ) |
| `GET` | `/users/{id}` | публичный профиль |
| `PATCH` | `/users/{id}` | роль/блокировка (только админ) |
| `DELETE` | `/users/{id}` | удаление (только админ) |

### Салоны / услуги / мастера

| Метод | Путь | Описание |
|---|---|---|
| `GET`/`POST` | `/salons` | каталог / создать салон |
| `GET` | `/salons/my` | мои салоны |
| `GET`/`PATCH`/`DELETE` | `/salons/{id}` | салон |
| `GET` | `/salons/{id}/availability` | свободные окна по времени (кто из мастеров свободен) |
| `GET` | `/cities` | справочник городов (первый шаг каталога) |
| `GET`/`POST` | `/services` | прайс (`?salon_id=`, `?include_inactive=`) / создать |
| `GET`/`PATCH`/`DELETE` | `/services/{id}` | услуга |
| `GET`/`POST` | `/masters` | мастера (`?salon_id=`) / создать мастера |
| `GET`/`PATCH`/`DELETE` | `/masters/{id}` | мастер |
| `POST`/`DELETE` | `/masters/{id}/services/{service_id}` | привязать/отвязать услугу |
| `GET` | `/masters/{id}/schedule` | рабочий график (публичный) |
| `PUT` | `/masters/{id}/schedule` | заменить график (владелец/мастер/админ) |
| `GET` | `/masters/{id}/time-off` | отпуска и отсутствия |
| `POST` | `/masters/{id}/time-off` | добавить отсутствие |
| `DELETE` | `/masters/{id}/time-off/{time_off_id}` | удалить отсутствие |

### Кабинет сотрудника

| Метод | Путь | Описание |
|---|---|---|
| `GET` | `/staff/salons` | мои рабочие точки |
| `GET` | `/staff?salon_id=` | сотрудники точки (владелец/админ) |
| `POST` | `/staff` | добавить сотрудника (владелец) |
| `PATCH` | `/staff/{id}` | роль/блокировка (владелец) |
| `DELETE` | `/staff/{id}` | убрать сотрудника (владелец) |
| `GET` | `/staff/salon/{id}/clients` | клиенты точки с телефонами |
| `GET` | `/staff/salon/{id}/schedule` | записи на день (сетка расписания) |
| `GET` | `/staff/salon/{id}/analytics` | сводка (только владелец) |

Права сотрудника (`salon_staff.permissions`) — владелец выдаёт и забирает
индивидуально через `PATCH /staff/{id}`:

| Право | Что разрешает |
|---|---|
| `appointments.view_all` | записи всех исполнителей точки |
| `appointments.manage` | создавать/переносить/менять статус/удалять |
| `appointments.mark_paid` | отмечать оплату |
| `clients.view` | клиенты с телефонами |
| `schedule.own` | свой график |
| `schedule.all` | графики всех исполнителей |
| `services.manage` | услуги салона |
| `staff.manage` | персонал и выдача прав |
| `analytics.view` | аналитика |
| `salon.manage` | настройки салона |
| `salon.delete` | удаление салона |

Шаблоны при создании (`POST /staff`, поле `template`):
`owner` — все права; `admin` — всё кроме `staff.manage` / `analytics.view` /
`salon.delete`; `master` — `schedule.own` + `clients.view`.

### Записи

| Метод | Путь | Описание |
|---|---|---|
| `POST` | `/appointments` | создать запись |
| `GET` | `/appointments` | список (фильтры: `status`, `master_id`, `salon_id`, `client_id`, `date_from`, `date_to`) |
| `GET` | `/appointments/{id}` | запись |
| `PATCH` | `/appointments/{id}` | перенос `/` статус `/` комментарий |
| `DELETE` | `/appointments/{id}` | удалить (владелец салона/админ) |
| `GET` | `/appointments/slots` | **свободные окна** (`master_id`, `service_id`, `date_from`, `date_to`) |

### Пример: свободные окна

```bash
curl "http://localhost:8000/api/v1/appointments/slots?master_id=1&service_id=2&date_from=2026-12-01&date_to=2026-12-03"
```

```json
{
  "master_id": 1,
  "service_id": 2,
  "timezone": "Europe/Moscow",
  "duration_minutes": 60,
  "date_from": "2026-12-01",
  "date_to": "2026-12-03",
  "slots": [
    {"start_time": "2026-12-01T07:00:00Z", "end_time": "2026-12-01T08:00:00Z"}
  ]
}
```

Учитываются рабочие часы, перерывы, отпуска, уже существующие записи,
`BOOKING_MIN_LEAD_MINUTES` и `BOOKING_HORIZON_DAYS`. Период по умолчанию —
7 дней, максимум — `SLOTS_MAX_DAYS` (31).

### Пример: график мастера

```json
PUT /api/v1/masters/1/schedule
{
  "items": [
    {
      "weekday": 0,
      "start_time": "10:00:00",
      "end_time": "20:00:00",
      "breaks": [{"start_time": "14:00:00", "end_time": "15:00:00"}]
    },
    {"weekday": 5, "start_time": "11:00:00", "end_time": "16:00:00"}
  ]
}
```

`weekday`: 0 — понедельник … 6 — воскресенье. Время — локальное для салона
(`salons.timezone`). Отсутствие дня в списке = выходной.

Пример создания записи:

```json
POST /api/v1/appointments
{
  "master_id": 1,
  "service_id": 2,
  "start_time": "2026-12-01T15:00:00+03:00",
  "comment": "первый визит"
}
```

`start_time` обязателен с часовым поясом; `end_time` считается сервером по
длительности услуги. Проверки при создании:

- вне рабочих часов / в перерыв / в отпуск → `422`;
- пересечение с другой записью к тому же мастеру → `409`;
- в прошлое или за горизонт бронирования → `422`.

## 🔔 Напоминания

Воркер (`python -m app.tasks.worker`) раз в 10 минут выбирает записи, до
которых осталось меньше `REMINDER_HOURS_BEFORE` часов, и отправляет письмо
(SMTP) и/или сообщение в Telegram, если у клиента заполнен `telegram_chat_id`.
После успешной отправки ставится `appointments.reminder_sent_at`, поэтому
повторных уведомлений нет. Отменённые и прошедшие записи пропускаются.

Без Redis (dev) можно прогнать один раз:

```bash
python -m app.tasks.worker --run-once
```

## 🔐 Отзыв токенов

В JWT есть claim `ver` (`users.token_version`). Смена пароля, `POST /auth/logout`
и блокировка пользователя администратором увеличивают версию — все ранее
выданные access/refresh-токены сразу перестают работать. Смена пароля
возвращает новую пару, чтобы текущее устройство осталось в системе.

## 🧪 Тесты

Тесты используют отдельную БД (`clicuster_test`), схема пересоздаётся и
накатываются миграции:

```bash
pytest                     # весь набор
pytest --cov=app           # с покрытием
pytest -q app/tests/test_api/test_appointments.py
```

По умолчанию `TEST_POSTGRES_DB=clicuster_test`; можно переопределить
переменной окружения.

## 🔒 Безопасность

- Пароли — bcrypt (SHA-256 pre-hash, совместимо со старыми хешами passlib)
- JWT подписывается HS256, проверяются `exp/iat/nbf/iss/aud` и тип токена
- Одинаковый ответ на неверный email и неверный пароль (защита от enumeration)
- Rate limit на `/auth/login` и `/auth/register`
- Разграничение прав на каждом эндпоинте (владелец салона / мастер / админ)
- Числовые id в путях валидируются (`ge=1`), входные схемы запрещают лишние поля
- Security-заголовки, `TrustedHostMiddleware` (при `ALLOWED_HOSTS`),
  CORS без `credentials` при wildcard-origin
- Внутренние ошибки не отдают наружу стек/детали SQL

## 🗺 Roadmap

Готово (MVP):

- [x] Модели: салон, мастер, услуга, запись
- [x] JWT-аутентификация, роли, отзыв токенов
- [x] CRUD салонов/услуг/мастеров
- [x] Онлайн-запись с защитой от двойного бронирования
- [x] Рабочий график мастера: часы, перерывы, отпуска
- [x] Свободные окна: `GET /appointments/slots`
- [x] Напоминания: email + Telegram (ARQ-воркер)
- [x] Тесты API + CI (GitHub Actions: ruff, mypy, pytest, docker build)

Следующие шаги:

- [ ] Публичная страница онлайн-записи (фронтенд)
- [ ] Дашборд владельца: выручка, загрузка, повторные визиты
- [ ] Онлайн-оплата / предоплата
- [ ] Отзывы и рейтинги мастеров
- [ ] Мультиарендность и лимиты тарифов
- [ ] Привязка Telegram-чата клиента через бота (сейчас chat_id задаётся вручную)
- [ ] Rate limit в Redis вместо памяти процесса

## 🤝 Contributing

1. Форкните репозиторий
2. Создайте ветку: `git checkout -b feature/my-feature`
3. Закоммитьте: `git commit -m "feat: add my feature"`
4. Запушьте и откройте Pull Request

Перед PR: `ruff check app && mypy app && pytest`.

## 📄 Лицензия

MIT. См. [LICENSE](LICENSE).

## 📬 Контакты

Автор: Иван Кузнецов · GitHub: [@DonFerz](https://github.com/DonFerz) ·
Telegram: [@DonFerz](https://t.me/DonFerz) · Email: <Don_Ferz@mail.ru>
