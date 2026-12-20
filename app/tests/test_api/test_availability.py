"""Тесты свободных окон «по времени» (availability).

ДОБАВЛЕНО 20.12.2026 (Фаза 1 MVP): второй сценарий клиента —
«удобное время, не важно к кому».
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from httpx import AsyncClient

from app.tests.utils import (
    attach_service,
    create_appointment,
    create_executor,
    create_salon,
    create_service,
    register,
)


def _next_weekday(weekday: int) -> str:
    today = datetime.now(timezone.utc).date()
    delta = (weekday - today.weekday()) % 7
    if delta == 0:
        delta = 7
    return (today + timedelta(days=delta)).isoformat()


async def _setup_two_masters(client: AsyncClient):
    owner = await register(client)
    salon = await create_salon(client, owner["headers"])
    service = await create_service(
        client, owner["headers"], salon["id"], duration_minutes=60
    )
    master_one = await create_executor(client, owner["headers"], salon["id"])
    master_two = await create_executor(client, owner["headers"], salon["id"])
    await attach_service(client, owner["headers"], master_one["id"], service["id"])
    await attach_service(client, owner["headers"], master_two["id"], service["id"])
    return owner, salon, service, master_one, master_two


async def test_availability_lists_both_masters(client: AsyncClient) -> None:
    owner, salon, service, master_one, master_two = await _setup_two_masters(client)
    day = _next_weekday(0)

    # Оба мастера работают по понедельникам 10:00–13:00.
    for master in (master_one, master_two):
        updated = await client.put(
            f"/api/v1/masters/{master['id']}/schedule",
            headers=owner["headers"],
            json={
                "items": [
                    {"weekday": 0, "start_time": "10:00", "end_time": "13:00"}
                ]
            },
        )
        assert updated.status_code == 200, updated.text

    response = await client.get(
        f"/api/v1/salons/{salon['id']}/availability",
        params={
            "service_id": service["id"],
            "date_from": day,
            "date_to": day,
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["salon_id"] == salon["id"]
    assert body["duration_minutes"] == 60
    assert len(body["slots"]) == 9  # 10:00–13:00, шаг 15, услуга 60

    first = body["slots"][0]
    assert sorted(first["staff_ids"]) == sorted(
        [master_one["id"], master_two["id"]]
    )


async def test_availability_excludes_busy_master(client: AsyncClient) -> None:
    owner, salon, service, master_one, master_two = await _setup_two_masters(client)
    day = _next_weekday(0)

    for master in (master_one, master_two):
        await client.put(
            f"/api/v1/masters/{master['id']}/schedule",
            headers=owner["headers"],
            json={
                "items": [
                    {"weekday": 0, "start_time": "10:00", "end_time": "13:00"}
                ]
            },
        )

    # Занимаем 10:00 у первого мастера.
    client_user = await register(client)
    start = datetime.combine(
        datetime.fromisoformat(day).date(),
        datetime.min.time().replace(hour=7),  # 10:00 MSK = 07:00 UTC
        tzinfo=timezone.utc,
    )
    created = await create_appointment(
        client,
        client_user["headers"],
        staff_id=master_one["id"],
        service_id=service["id"],
        start_time=start,
    )
    assert created["id"]

    response = await client.get(
        f"/api/v1/salons/{salon['id']}/availability",
        params={
            "service_id": service["id"],
            "date_from": day,
            "date_to": day,
        },
    )
    body = response.json()
    slot_10 = next(
        slot for slot in body["slots"] if slot["start_time"].startswith(f"{day}T07:00")
    )
    # Первый мастер занят — свободен только второй.
    assert slot_10["staff_ids"] == [master_two["id"]]


async def test_availability_ignores_master_without_service(
    client: AsyncClient,
) -> None:
    owner, salon, service, master_one, _master_two = await _setup_two_masters(client)
    # У второго мастера услугу отвязываем.
    await client.delete(
        f"/api/v1/masters/{_master_two['id']}/services/{service['id']}",
        headers=owner["headers"],
    )
    day = _next_weekday(0)
    await client.put(
        f"/api/v1/masters/{master_one['id']}/schedule",
        headers=owner["headers"],
        json={"items": [{"weekday": 0, "start_time": "10:00", "end_time": "12:00"}]},
    )

    response = await client.get(
        f"/api/v1/salons/{salon['id']}/availability",
        params={"service_id": service["id"], "date_from": day, "date_to": day},
    )
    assert response.status_code == 200
    for slot in response.json()["slots"]:
        assert slot["staff_ids"] == [master_one["id"]]


async def test_availability_unknown_salon(client: AsyncClient) -> None:
    owner, _salon, service, *_ = await _setup_two_masters(client)
    response = await client.get(
        "/api/v1/salons/999999/availability",
        params={"service_id": service["id"]},
    )
    assert response.status_code == 404


async def test_availability_service_from_other_salon(client: AsyncClient) -> None:
    owner, _salon, _service, *_ = await _setup_two_masters(client)
    other_salon = await create_salon(client, owner["headers"])
    foreign_service = await create_service(
        client, owner["headers"], other_salon["id"]
    )
    response = await client.get(
        f"/api/v1/salons/{other_salon['id']}/availability",
        params={"service_id": _service["id"]},
    )
    assert response.status_code == 422
    assert foreign_service["id"] != _service["id"]
