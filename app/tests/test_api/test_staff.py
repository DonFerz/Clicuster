"""Тесты кабинета сотрудника: роли, права, клиенты, аналитика.

ДОБАВЛЕНО 20.12.2026 (Фаза 1 MVP).
"""

from __future__ import annotations

from httpx import AsyncClient

from app.tests.utils import (
    DEFAULT_PASSWORD,
    attach_service,
    create_appointment,
    create_master,
    create_salon,
    create_service,
    create_staff,
    login_headers,
    register,
)


async def _setup(client: AsyncClient):
    """Салон + услуга + мастер + запись клиента."""
    owner = await register(client)
    salon = await create_salon(client, owner["headers"])
    service = await create_service(client, owner["headers"], salon["id"])
    master = await create_master(client, owner["headers"], salon["id"])
    await attach_service(client, owner["headers"], master["id"], service["id"])
    client_user = await register(client)
    appointment = await create_appointment(
        client,
        client_user["headers"],
        master_id=master["id"],
        service_id=service["id"],
    )
    return owner, salon, service, master, client_user, appointment


async def test_owner_creates_admin_and_sees_staff_list(
    client: AsyncClient,
) -> None:
    owner, salon, *_ = await _setup(client)

    admin = await create_staff(
        client, owner["headers"], salon["id"], position="admin"
    )
    assert admin["position"] == "admin"
    assert admin["user"]["role"] == "staff"

    listing = await client.get(
        "/api/v1/staff", headers=owner["headers"], params={"salon_id": salon["id"]}
    )
    assert listing.status_code == 200, listing.text
    # В setup уже создан мастер — он тоже сотрудник точки.
    positions = {row["position"] for row in listing.json()}
    assert positions == {"owner", "admin", "master"}


async def test_staff_salons_lists_working_points(client: AsyncClient) -> None:
    owner, salon, _service, master, *_ = await _setup(client)
    admin = await create_staff(client, owner["headers"], salon["id"])

    owner_points = await client.get(
        "/api/v1/staff/salons", headers=owner["headers"]
    )
    assert owner_points.status_code == 200
    assert owner_points.json()[0]["position"] == "owner"
    assert owner_points.json()[0]["salon_id"] == salon["id"]

    admin_headers = await login_headers(client, admin["email"], DEFAULT_PASSWORD)
    admin_points = await client.get("/api/v1/staff/salons", headers=admin_headers)
    assert admin_points.status_code == 200
    assert admin_points.json()[0]["position"] == "admin"

    master_headers = await login_headers(client, master["email"], DEFAULT_PASSWORD)
    master_points = await client.get(
        "/api/v1/staff/salons", headers=master_headers
    )
    assert master_points.json()[0]["position"] == "master"


async def test_admin_sees_all_salon_appointments(client: AsyncClient) -> None:
    owner, salon, _service, _master, _client_user, appointment = await _setup(client)
    admin = await create_staff(client, owner["headers"], salon["id"])
    admin_headers = await login_headers(client, admin["email"], DEFAULT_PASSWORD)

    # Сетка запрашивается на день записи (по умолчанию — сегодня).
    day = appointment["start_time"][:10]
    schedule = await client.get(
        f"/api/v1/staff/salon/{salon['id']}/schedule",
        headers=admin_headers,
        params={"day": day},
    )
    assert schedule.status_code == 200, schedule.text
    ids = [row["id"] for row in schedule.json()]
    assert appointment["id"] in ids


async def test_master_sees_only_own_appointments(client: AsyncClient) -> None:
    owner, salon, service, master_one, _client_user, appointment = await _setup(client)
    master_two = await create_master(client, owner["headers"], salon["id"])
    await attach_service(client, owner["headers"], master_two["id"], service["id"])

    master_two_headers = await login_headers(
        client, master_two["email"], DEFAULT_PASSWORD
    )
    schedule = await client.get(
        f"/api/v1/staff/salon/{salon['id']}/schedule",
        headers=master_two_headers,
    )
    assert schedule.status_code == 200
    assert schedule.json() == []

    # даже с чужим master_id фильтр не обходится
    forced = await client.get(
        f"/api/v1/staff/salon/{salon['id']}/schedule",
        headers=master_two_headers,
        params={"master_id": master_one["id"]},
    )
    assert forced.status_code == 200
    assert forced.json() == []


async def test_stranger_has_no_access_to_staff_endpoints(
    client: AsyncClient,
) -> None:
    _owner, salon, *_ = await _setup(client)
    stranger = await register(client)

    response = await client.get(
        f"/api/v1/staff/salon/{salon['id']}/schedule",
        headers=stranger["headers"],
    )
    assert response.status_code == 403


async def test_only_owner_manages_staff(client: AsyncClient) -> None:
    owner, salon, *_ = await _setup(client)
    admin = await create_staff(client, owner["headers"], salon["id"])
    admin_headers = await login_headers(client, admin["email"], DEFAULT_PASSWORD)

    forbidden = await client.post(
        "/api/v1/staff",
        headers=admin_headers,
        json={
            "full_name": "Second Admin",
            "email": "second_admin@example.com",
            "phone": "+79990000011",
            "password": DEFAULT_PASSWORD,
            "salon_id": salon["id"],
            "position": "admin",
        },
    )
    assert forbidden.status_code == 403


async def test_analytics_owner_only(client: AsyncClient) -> None:
    owner, salon, _service, _master, _client_user, appointment = await _setup(client)
    admin = await create_staff(client, owner["headers"], salon["id"])
    admin_headers = await login_headers(client, admin["email"], DEFAULT_PASSWORD)

    day = appointment["start_time"][:10]
    owner_view = await client.get(
        f"/api/v1/staff/salon/{salon['id']}/analytics",
        headers=owner["headers"],
        params={"date_from": day, "date_to": day},
    )
    assert owner_view.status_code == 200, owner_view.text
    body = owner_view.json()
    assert body["appointments_total"] == 1
    assert body["pending"] == 1
    assert len(body["load_by_master"]) == 1

    admin_view = await client.get(
        f"/api/v1/staff/salon/{salon['id']}/analytics",
        headers=admin_headers,
        params={"date_from": day, "date_to": day},
    )
    assert admin_view.status_code == 403


async def test_clients_list_contains_phone(client: AsyncClient) -> None:
    owner, salon, _service, _master, client_user, _appointment = await _setup(client)

    response = await client.get(
        f"/api/v1/staff/salon/{salon['id']}/clients",
        headers=owner["headers"],
    )
    assert response.status_code == 200, response.text
    clients = response.json()
    assert len(clients) == 1
    assert clients[0]["id"] == client_user["user_id"]
    assert clients[0]["phone"] == client_user["payload"]["phone"]
    assert clients[0]["visits"] == 1


async def test_master_sees_only_own_clients(client: AsyncClient) -> None:
    owner, salon, service, master_one, _client_user, _appointment = await _setup(client)
    master_two = await create_master(client, owner["headers"], salon["id"])
    await attach_service(client, owner["headers"], master_two["id"], service["id"])

    master_two_headers = await login_headers(
        client, master_two["email"], DEFAULT_PASSWORD
    )
    response = await client.get(
        f"/api/v1/staff/salon/{salon['id']}/clients",
        headers=master_two_headers,
    )
    assert response.status_code == 200
    assert response.json() == []


async def test_staff_can_mark_paid_client_cannot(client: AsyncClient) -> None:
    owner, salon, _service, _master, client_user, appointment = await _setup(client)
    admin = await create_staff(client, owner["headers"], salon["id"])
    admin_headers = await login_headers(client, admin["email"], DEFAULT_PASSWORD)

    paid = await client.patch(
        f"/api/v1/appointments/{appointment['id']}",
        headers=admin_headers,
        json={"is_paid": True},
    )
    assert paid.status_code == 200, paid.text
    assert paid.json()["is_paid"] is True

    forbidden = await client.patch(
        f"/api/v1/appointments/{appointment['id']}",
        headers=client_user["headers"],
        json={"is_paid": False},
    )
    assert forbidden.status_code == 403


async def test_no_show_transition(client: AsyncClient) -> None:
    owner, _salon, _service, _master, _client_user, appointment = await _setup(client)

    confirmed = await client.patch(
        f"/api/v1/appointments/{appointment['id']}",
        headers=owner["headers"],
        json={"status": "confirmed"},
    )
    assert confirmed.status_code == 200

    no_show = await client.patch(
        f"/api/v1/appointments/{appointment['id']}",
        headers=owner["headers"],
        json={"status": "no_show"},
    )
    assert no_show.status_code == 200, no_show.text
    assert no_show.json()["status"] == "no_show"

    # финальный статус изменить нельзя
    revert = await client.patch(
        f"/api/v1/appointments/{appointment['id']}",
        headers=owner["headers"],
        json={"status": "confirmed"},
    )
    assert revert.status_code == 409


async def test_owner_cannot_be_removed_or_demoted(client: AsyncClient) -> None:
    owner, salon, *_ = await _setup(client)
    staff_list = (
        await client.get(
            "/api/v1/staff",
            headers=owner["headers"],
            params={"salon_id": salon["id"]},
        )
    ).json()
    owner_row = next(row for row in staff_list if row["position"] == "owner")

    demote = await client.patch(
        f"/api/v1/staff/{owner_row['id']}",
        headers=owner["headers"],
        json={"position": "admin"},
    )
    assert demote.status_code == 409

    remove = await client.delete(
        f"/api/v1/staff/{owner_row['id']}", headers=owner["headers"]
    )
    assert remove.status_code == 409


async def test_owner_removes_admin(client: AsyncClient) -> None:
    owner, salon, *_ = await _setup(client)
    admin = await create_staff(client, owner["headers"], salon["id"])

    response = await client.delete(
        f"/api/v1/staff/{admin['id']}", headers=owner["headers"]
    )
    assert response.status_code == 204

    listing = await client.get(
        "/api/v1/staff",
        headers=owner["headers"],
        params={"salon_id": salon["id"]},
    )
    # Мастер из setup остаётся сотрудником, администратор удалён.
    assert [row["position"] for row in listing.json()] == ["owner", "master"]


async def test_master_position_requires_master_profile(
    client: AsyncClient,
) -> None:
    owner, salon, *_ = await _setup(client)

    response = await client.post(
        "/api/v1/staff",
        headers=owner["headers"],
        json={
            "full_name": "No Profile",
            "email": "no_profile@example.com",
            "phone": "+79990000012",
            "password": DEFAULT_PASSWORD,
            "salon_id": salon["id"],
            "position": "master",
        },
    )
    assert response.status_code == 409
