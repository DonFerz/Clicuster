"""Тесты рабочего графика и свободных окон.

ДОБАВЛЕНО 26.11.2026 (доведение до MVP): проверяем то, чего раньше не было —
график мастера, перерывы, отпуска, расчёт слотов и запрет записи вне графика.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

from httpx import AsyncClient

from app.tests.utils import (
    DEFAULT_PASSWORD,
    attach_service,
    create_master,
    create_salon,
    create_service,
    login,
    register,
)


def _next_weekday(weekday: int, *, weeks_ahead: int = 1) -> date:
    """Ближайшая дата с нужным днём недели (0 = понедельник)."""
    today = datetime.now(timezone.utc).date()
    delta = (weekday - today.weekday()) % 7
    if delta == 0:
        delta = 7
    return today + timedelta(days=delta + 7 * (weeks_ahead - 1))


async def _setup(client: AsyncClient, *, duration: int = 60):
    owner = await register(client)
    salon = await create_salon(client, owner["headers"])
    service = await create_service(
        client, owner["headers"], salon["id"], duration_minutes=duration
    )
    master = await create_master(client, owner["headers"], salon["id"])
    await attach_service(client, owner["headers"], master["id"], service["id"])
    return owner, salon, service, master


async def test_new_master_gets_default_schedule(client: AsyncClient) -> None:
    _owner, _salon, _service, master = await _setup(client)

    response = await client.get(f"/api/v1/masters/{master['id']}/schedule")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["timezone"] == "Europe/Moscow"
    assert len(body["items"]) == 7
    assert {item["weekday"] for item in body["items"]} == set(range(7))
    for item in body["items"]:
        assert item["start_time"] == "10:00:00"
        assert item["end_time"] == "20:00:00"


async def test_owner_replaces_schedule_with_break(client: AsyncClient) -> None:
    owner, _salon, _service, master = await _setup(client)

    payload = {
        "items": [
            {
                "weekday": 0,
                "start_time": "09:00:00",
                "end_time": "18:00:00",
                "breaks": [{"start_time": "13:00:00", "end_time": "14:00:00"}],
            },
            {
                "weekday": 2,
                "start_time": "10:00:00",
                "end_time": "16:00:00",
            },
        ]
    }
    response = await client.put(
        f"/api/v1/masters/{master['id']}/schedule",
        headers=owner["headers"],
        json=payload,
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert len(body["items"]) == 2
    assert body["items"][0]["breaks"][0]["start_time"] == "13:00:00"

    # выходной (вторник) больше не рабочий
    slots = await client.get(
        "/api/v1/appointments/slots",
        params={
            "master_id": master["id"],
            "service_id": _service["id"],
            "date_from": _next_weekday(1).isoformat(),
            "date_to": _next_weekday(1).isoformat(),
        },
    )
    assert slots.status_code == 200, slots.text
    assert slots.json()["slots"] == []


async def test_schedule_permissions(client: AsyncClient) -> None:
    _owner, _salon, _service, master = await _setup(client)
    stranger = await register(client)

    response = await client.put(
        f"/api/v1/masters/{master['id']}/schedule",
        headers=stranger["headers"],
        json={"items": []},
    )
    assert response.status_code == 403

    # сам мастер может менять свой график
    login_response = await login(client, master["email"], DEFAULT_PASSWORD)
    master_headers = {
        "Authorization": f"Bearer {login_response.json()['access_token']}"
    }
    own = await client.put(
        f"/api/v1/masters/{master['id']}/schedule",
        headers=master_headers,
        json={
            "items": [
                {"weekday": 1, "start_time": "11:00", "end_time": "19:00"}
            ]
        },
    )
    assert own.status_code == 200, own.text


async def test_schedule_validation(client: AsyncClient) -> None:
    owner, _salon, _service, master = await _setup(client)
    url = f"/api/v1/masters/{master['id']}/schedule"

    bad_order = await client.put(
        url,
        headers=owner["headers"],
        json={"items": [{"weekday": 0, "start_time": "18:00", "end_time": "10:00"}]},
    )
    assert bad_order.status_code == 422

    bad_weekday = await client.put(
        url,
        headers=owner["headers"],
        json={"items": [{"weekday": 9, "start_time": "10:00", "end_time": "18:00"}]},
    )
    assert bad_weekday.status_code == 422

    duplicate = await client.put(
        url,
        headers=owner["headers"],
        json={
            "items": [
                {"weekday": 1, "start_time": "10:00", "end_time": "18:00"},
                {"weekday": 1, "start_time": "11:00", "end_time": "19:00"},
            ]
        },
    )
    assert duplicate.status_code == 422

    break_outside = await client.put(
        url,
        headers=owner["headers"],
        json={
            "items": [
                {
                    "weekday": 1,
                    "start_time": "10:00",
                    "end_time": "18:00",
                    "breaks": [{"start_time": "09:00", "end_time": "09:30"}],
                }
            ]
        },
    )
    assert break_outside.status_code == 422


async def test_slots_respect_working_hours(client: AsyncClient) -> None:
    owner, _salon, service, master = await _setup(client, duration=60)
    day = _next_weekday(0)  # понедельник

    await client.put(
        f"/api/v1/masters/{master['id']}/schedule",
        headers=owner["headers"],
        json={
            "items": [
                {"weekday": 0, "start_time": "10:00", "end_time": "13:00"}
            ]
        },
    )

    response = await client.get(
        "/api/v1/appointments/slots",
        params={
            "master_id": master["id"],
            "service_id": service["id"],
            "date_from": day.isoformat(),
            "date_to": day.isoformat(),
        },
    )
    assert response.status_code == 200, response.text
    slots = response.json()["slots"]
    # Окно 10:00–13:00 (3 ч), услуга 60 мин, шаг сетки 15 мин:
    # начала 10:00, 10:15, ... 12:00 → 9 вариантов.
    assert len(slots) == 9
    assert slots[0]["start_time"].startswith(f"{day}T07:00:00")
    assert slots[-1]["start_time"].startswith(f"{day}T09:00:00")
    assert slots[-1]["end_time"].startswith(f"{day}T10:00:00")


async def test_slots_exclude_break(client: AsyncClient) -> None:
    owner, _salon, service, master = await _setup(client, duration=60)
    day = _next_weekday(0)

    await client.put(
        f"/api/v1/masters/{master['id']}/schedule",
        headers=owner["headers"],
        json={
            "items": [
                {
                    "weekday": 0,
                    "start_time": "10:00",
                    "end_time": "14:00",
                    "breaks": [{"start_time": "11:00", "end_time": "12:00"}],
                }
            ]
        },
    )
    response = await client.get(
        "/api/v1/appointments/slots",
        params={
            "master_id": master["id"],
            "service_id": service["id"],
            "date_from": day.isoformat(),
            "date_to": day.isoformat(),
        },
    )
    slots = response.json()["slots"]
    starts = [slot["start_time"] for slot in slots]
    # 07:00 UTC = 10:00 MSK; 08:00 — начало перерыва, его быть не должно
    assert f"{day}T07:00:00Z" in starts or any(
        s.startswith(f"{day}T07:00:00") for s in starts
    )
    assert not any(s.startswith(f"{day}T08:00:00") for s in starts)


async def test_slots_exclude_existing_appointment(client: AsyncClient) -> None:
    owner, _salon, service, master = await _setup(client, duration=60)
    day = _next_weekday(0)

    await client.put(
        f"/api/v1/masters/{master['id']}/schedule",
        headers=owner["headers"],
        json={"items": [{"weekday": 0, "start_time": "10:00", "end_time": "13:00"}]},
    )

    client_user = await register(client)
    start = datetime.combine(
        day, datetime.min.time().replace(hour=7), tzinfo=timezone.utc
    )
    created = await client.post(
        "/api/v1/appointments",
        headers=client_user["headers"],
        json={
            "master_id": master["id"],
            "service_id": service["id"],
            "start_time": start.isoformat(),
        },
    )
    assert created.status_code == 201, created.text

    response = await client.get(
        "/api/v1/appointments/slots",
        params={
            "master_id": master["id"],
            "service_id": service["id"],
            "date_from": day.isoformat(),
            "date_to": day.isoformat(),
        },
    )
    slots = response.json()["slots"]
    # Занятое окно 10:00–11:00 отсекает начала 10:00, 10:15, 10:30, 10:45
    # (они пересекаются с записью), остаётся 5 вариантов из 9.
    assert len(slots) == 5
    assert not any(s["start_time"].startswith(f"{day}T07:00") for s in slots)


async def test_booking_outside_schedule_rejected(client: AsyncClient) -> None:
    owner, _salon, service, master = await _setup(client, duration=60)
    day = _next_weekday(0)

    await client.put(
        f"/api/v1/masters/{master['id']}/schedule",
        headers=owner["headers"],
        json={"items": [{"weekday": 0, "start_time": "10:00", "end_time": "13:00"}]},
    )

    client_user = await register(client)
    late = datetime.combine(
        day, datetime.min.time().replace(hour=18), tzinfo=timezone.utc
    )
    response = await client.post(
        "/api/v1/appointments",
        headers=client_user["headers"],
        json={
            "master_id": master["id"],
            "service_id": service["id"],
            "start_time": late.isoformat(),
        },
    )
    assert response.status_code == 422
    assert "working hours" in response.json()["detail"]


async def test_booking_on_day_off_rejected(client: AsyncClient) -> None:
    owner, _salon, service, master = await _setup(client)
    day = _next_weekday(0)

    await client.put(
        f"/api/v1/masters/{master['id']}/schedule",
        headers=owner["headers"],
        json={"items": [{"weekday": 2, "start_time": "10:00", "end_time": "18:00"}]},
    )

    client_user = await register(client)
    start = datetime.combine(
        day, datetime.min.time().replace(hour=9), tzinfo=timezone.utc
    )
    response = await client.post(
        "/api/v1/appointments",
        headers=client_user["headers"],
        json={
            "master_id": master["id"],
            "service_id": service["id"],
            "start_time": start.isoformat(),
        },
    )
    assert response.status_code == 422
    assert "does not work" in response.json()["detail"]


async def test_time_off_blocks_slots_and_booking(client: AsyncClient) -> None:
    owner, salon, service, master = await _setup(client)
    day = _next_weekday(0)

    await client.put(
        f"/api/v1/masters/{master['id']}/schedule",
        headers=owner["headers"],
        json={"items": [{"weekday": 0, "start_time": "10:00", "end_time": "13:00"}]},
    )

    day_start = datetime.combine(
        day, datetime.min.time(), tzinfo=timezone.utc
    ) - timedelta(hours=3)  # 00:00 MSK
    created = await client.post(
        f"/api/v1/masters/{master['id']}/time-off",
        headers=owner["headers"],
        json={
            "date_from": day_start.isoformat(),
            "date_to": (day_start + timedelta(days=1)).isoformat(),
            "reason": "Отпуск",
        },
    )
    assert created.status_code == 201, created.text

    listing = await client.get(f"/api/v1/masters/{master['id']}/time-off")
    assert listing.status_code == 200
    assert len(listing.json()) == 1

    slots = await client.get(
        "/api/v1/appointments/slots",
        params={
            "master_id": master["id"],
            "service_id": service["id"],
            "date_from": day.isoformat(),
            "date_to": day.isoformat(),
        },
    )
    assert slots.json()["slots"] == []

    client_user = await register(client)
    start = datetime.combine(
        day, datetime.min.time().replace(hour=7), tzinfo=timezone.utc
    )
    blocked = await client.post(
        "/api/v1/appointments",
        headers=client_user["headers"],
        json={
            "master_id": master["id"],
            "service_id": service["id"],
            "start_time": start.isoformat(),
        },
    )
    assert blocked.status_code == 422
    assert "time off" in blocked.json()["detail"]


async def test_time_off_delete_restores_slots(client: AsyncClient) -> None:
    owner, _salon, service, master = await _setup(client)
    day = _next_weekday(0)

    await client.put(
        f"/api/v1/masters/{master['id']}/schedule",
        headers=owner["headers"],
        json={"items": [{"weekday": 0, "start_time": "10:00", "end_time": "13:00"}]},
    )
    day_start = datetime.combine(
        day, datetime.min.time(), tzinfo=timezone.utc
    ) - timedelta(hours=3)
    created = await client.post(
        f"/api/v1/masters/{master['id']}/time-off",
        headers=owner["headers"],
        json={
            "date_from": day_start.isoformat(),
            "date_to": (day_start + timedelta(days=1)).isoformat(),
        },
    )
    time_off_id = created.json()["id"]

    removed = await client.delete(
        f"/api/v1/masters/{master['id']}/time-off/{time_off_id}",
        headers=owner["headers"],
    )
    assert removed.status_code == 204

    slots = await client.get(
        "/api/v1/appointments/slots",
        params={
            "master_id": master["id"],
            "service_id": service["id"],
            "date_from": day.isoformat(),
            "date_to": day.isoformat(),
        },
    )
    assert len(slots.json()["slots"]) == 9


async def test_slots_period_validation(client: AsyncClient) -> None:
    _owner, _salon, service, master = await _setup(client)

    too_long = await client.get(
        "/api/v1/appointments/slots",
        params={
            "master_id": master["id"],
            "service_id": service["id"],
            "date_from": "2030-01-01",
            "date_to": "2030-06-01",
        },
    )
    assert too_long.status_code == 422

    reversed_period = await client.get(
        "/api/v1/appointments/slots",
        params={
            "master_id": master["id"],
            "service_id": service["id"],
            "date_from": "2030-05-01",
            "date_to": "2030-01-01",
        },
    )
    assert reversed_period.status_code == 422


async def test_slots_unknown_master_returns_404(client: AsyncClient) -> None:
    _owner, _salon, service, _master = await _setup(client)
    response = await client.get(
        "/api/v1/appointments/slots",
        params={"master_id": 999999, "service_id": service["id"]},
    )
    assert response.status_code == 404


async def test_slots_service_not_provided_by_master(client: AsyncClient) -> None:
    owner, salon, _service, master = await _setup(client)
    extra = await create_service(client, owner["headers"], salon["id"])

    response = await client.get(
        "/api/v1/appointments/slots",
        params={"master_id": master["id"], "service_id": extra["id"]},
    )
    assert response.status_code == 422


async def test_schedule_empty_blocks_all_booking(client: AsyncClient) -> None:
    owner, _salon, service, master = await _setup(client)
    await client.put(
        f"/api/v1/masters/{master['id']}/schedule",
        headers=owner["headers"],
        json={"items": []},
    )

    client_user = await register(client)
    day = _next_weekday(0)
    start = datetime.combine(
        day, datetime.min.time().replace(hour=9), tzinfo=timezone.utc
    )
    response = await client.post(
        "/api/v1/appointments",
        headers=client_user["headers"],
        json={
            "master_id": master["id"],
            "service_id": service["id"],
            "start_time": start.isoformat(),
        },
    )
    assert response.status_code == 422
