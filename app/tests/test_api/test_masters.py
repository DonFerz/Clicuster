"""Тесты исполнителей (бывшие «мастера»).

ОБНОВЛЕНО 21.12.2026 (рефакторинг «один аккаунт + права»): таблица
``masters`` слита в ``salon_staff``. Исполнитель — сотрудник с услугами
и графиком; путь ``/masters`` сохранён, id = ``salon_staff.id``.
"""

from __future__ import annotations

from httpx import AsyncClient

from app.tests.utils import (
    DEFAULT_PASSWORD,
    attach_service,
    create_appointment,
    create_executor,
    create_salon,
    create_service,
    create_staff,
    login,
    login_headers,
    register,
)


async def _setup(client: AsyncClient):
    owner = await register(client)
    salon = await create_salon(client, owner["headers"])
    service = await create_service(client, owner["headers"], salon["id"])
    executor = await create_executor(client, owner["headers"], salon["id"])
    await attach_service(
        client, owner["headers"], executor["id"], service["id"]
    )
    return owner, salon, service, executor


async def test_create_executor_creates_staff_account(
    client: AsyncClient,
) -> None:
    owner, salon, _service, executor = await _setup(client)

    assert executor["salon_id"] == salon["id"]
    assert executor["user"]["role"] == "staff"

    # Исполнитель входит под своим паролем и видит рабочую точку.
    response = await login(client, executor["email"], DEFAULT_PASSWORD)
    assert response.status_code == 200
    headers = await login_headers(client, executor["email"], DEFAULT_PASSWORD)
    me = await client.get("/api/v1/users/me", headers=headers)
    assert me.status_code == 200
    assert me.json()["role"] == "staff"


async def test_executor_appears_publicly_only_with_services(
    client: AsyncClient,
) -> None:
    owner = await register(client)
    salon = await create_salon(client, owner["headers"])
    service = await create_service(client, owner["headers"], salon["id"])
    executor = await create_executor(client, owner["headers"], salon["id"])

    before = await client.get(
        "/api/v1/masters", params={"salon_id": salon["id"]}
    )
    assert before.status_code == 200
    assert before.json() == []

    await attach_service(
        client, owner["headers"], executor["id"], service["id"]
    )
    after = await client.get("/api/v1/masters", params={"salon_id": salon["id"]})
    assert [row["id"] for row in after.json()] == [executor["id"]]
    assert after.json()[0]["service_ids"] == [service["id"]]


async def test_create_executor_duplicate_email(client: AsyncClient) -> None:
    owner = await register(client)
    salon = await create_salon(client, owner["headers"])
    await create_executor(client, owner["headers"], salon["id"])

    response = await client.post(
        "/api/v1/masters",
        headers=owner["headers"],
        json={
            "full_name": "Duplicate",
            "email": owner["payload"]["email"],
            "phone": "+79990000009",
            "password": DEFAULT_PASSWORD,
            "salon_id": salon["id"],
        },
    )
    assert response.status_code == 409


async def test_stranger_cannot_create_executor(client: AsyncClient) -> None:
    owner = await register(client)
    stranger = await register(client)
    salon = await create_salon(client, owner["headers"])

    response = await client.post(
        "/api/v1/masters",
        headers=stranger["headers"],
        json={
            "full_name": "Intruder",
            "email": "intruder@example.com",
            "phone": "+79990000008",
            "password": DEFAULT_PASSWORD,
            "salon_id": salon["id"],
        },
    )
    assert response.status_code == 403


async def test_service_from_other_salon_rejected(client: AsyncClient) -> None:
    owner, _salon, _service, executor = await _setup(client)
    other_salon = await create_salon(client, owner["headers"])
    foreign_service = await create_service(
        client, owner["headers"], other_salon["id"]
    )

    response = await client.post(
        f"/api/v1/masters/{executor['id']}/services/{foreign_service['id']}",
        headers=owner["headers"],
    )
    assert response.status_code == 409


async def test_executor_manages_own_schedule(client: AsyncClient) -> None:
    owner, _salon, _service, executor = await _setup(client)
    executor_headers = await login_headers(
        client, executor["email"], DEFAULT_PASSWORD
    )

    # Право schedule.own даёт доступ к своему графику.
    ok = await client.put(
        f"/api/v1/masters/{executor['id']}/schedule",
        headers=executor_headers,
        json={
            "items": [
                {"weekday": 0, "start_time": "10:00", "end_time": "18:00"}
            ]
        },
    )
    assert ok.status_code == 200, ok.text

    # Но не к чужому: нужен schedule.all.
    second = await create_executor(client, owner["headers"], owner and _salon["id"])
    denied = await client.put(
        f"/api/v1/masters/{second['id']}/schedule",
        headers=executor_headers,
        json={
            "items": [
                {"weekday": 0, "start_time": "10:00", "end_time": "18:00"}
            ]
        },
    )
    assert denied.status_code == 403
    assert "schedule.all" in denied.json()["detail"]


async def test_admin_cannot_hire_but_can_manage_services(
    client: AsyncClient,
) -> None:
    owner, salon, service, executor = await _setup(client)
    admin = await create_staff(client, owner["headers"], salon["id"])
    admin_headers = await login_headers(client, admin["email"], DEFAULT_PASSWORD)

    # Нет staff.manage → нельзя создавать исполнителя.
    forbidden = await client.post(
        "/api/v1/masters",
        headers=admin_headers,
        json={
            "full_name": "New Executor",
            "email": "new_executor@example.com",
            "phone": "+79990000031",
            "password": DEFAULT_PASSWORD,
            "salon_id": salon["id"],
        },
    )
    assert forbidden.status_code == 403

    # Нет services.manage? — есть: шаблон admin включает services.manage.
    extra = await create_service(client, owner["headers"], salon["id"])
    attached = await client.post(
        f"/api/v1/masters/{executor['id']}/services/{extra['id']}",
        headers=admin_headers,
    )
    assert attached.status_code == 204, attached.text


async def test_public_list_hides_inactive_executors(
    client: AsyncClient,
) -> None:
    owner, salon, _service, executor = await _setup(client)

    await client.patch(
        f"/api/v1/masters/{executor['id']}",
        headers=owner["headers"],
        json={"is_active": False},
    )

    listing = await client.get(
        "/api/v1/masters", params={"salon_id": salon["id"]}
    )
    assert listing.json() == []

    hidden = await client.get(
        "/api/v1/masters",
        params={"salon_id": salon["id"], "include_inactive": "true"},
    )
    assert len(hidden.json()) == 1


async def test_delete_executor_with_appointments_returns_409(
    client: AsyncClient,
) -> None:
    owner, _salon, service, executor = await _setup(client)
    client_user = await register(client)
    await create_appointment(
        client,
        client_user["headers"],
        staff_id=executor["id"],
        service_id=service["id"],
    )

    response = await client.delete(
        f"/api/v1/masters/{executor['id']}", headers=owner["headers"]
    )
    assert response.status_code == 409


async def test_unknown_executor_returns_404(client: AsyncClient) -> None:
    response = await client.get("/api/v1/masters/999999")
    assert response.status_code == 404
