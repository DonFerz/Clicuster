"""Тесты кабинета сотрудника: права, роли, клиенты, аналитика.

ОБНОВЛЕНО 21.12.2026 (рефакторинг «один аккаунт + права»): вместо позиций
owner/admin/master проверяются наборы прав и их выдача/отзыв владельцем.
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
    login_headers,
    register,
)


async def _setup(client: AsyncClient):
    """Салон + услуга + исполнитель + запись клиента."""
    owner = await register(client)
    salon = await create_salon(client, owner["headers"])
    service = await create_service(client, owner["headers"], salon["id"])
    executor = await create_executor(client, owner["headers"], salon["id"])
    await attach_service(
        client, owner["headers"], executor["id"], service["id"]
    )
    client_user = await register(client)
    appointment = await create_appointment(
        client,
        client_user["headers"],
        staff_id=executor["id"],
        service_id=service["id"],
    )
    return owner, salon, service, executor, client_user, appointment


async def test_owner_creates_admin_with_template(client: AsyncClient) -> None:
    owner, salon, *_ = await _setup(client)

    admin = await create_staff(
        client, owner["headers"], salon["id"], template="admin"
    )
    assert admin["user"]["role"] == "staff"
    perms = set(admin["permissions"])
    assert "appointments.manage" in perms
    assert "appointments.view_all" in perms
    assert "analytics.view" not in perms
    assert "staff.manage" not in perms


async def test_staff_can_get_custom_permissions(client: AsyncClient) -> None:
    owner, salon, *_ = await _setup(client)

    staff = await create_staff(
        client,
        owner["headers"],
        salon["id"],
        permissions=["clients.view"],
    )
    assert staff["permissions"] == ["clients.view"]


async def test_unknown_permission_rejected(client: AsyncClient) -> None:
    owner, salon, *_ = await _setup(client)
    response = await client.post(
        "/api/v1/staff",
        headers=owner["headers"],
        json={
            "full_name": "Bad",
            "email": "bad_perms@example.com",
            "phone": "+79990000021",
            "password": DEFAULT_PASSWORD,
            "salon_id": salon["id"],
            "permissions": ["hack.everything"],
        },
    )
    assert response.status_code == 422


async def test_staff_salons_lists_working_points(client: AsyncClient) -> None:
    owner, salon, _service, executor, *_ = await _setup(client)
    admin = await create_staff(client, owner["headers"], salon["id"])

    owner_points = await client.get(
        "/api/v1/staff/salons", headers=owner["headers"]
    )
    assert owner_points.status_code == 200
    point = owner_points.json()[0]
    assert point["salon_id"] == salon["id"]
    assert point["is_owner"] is True
    assert "analytics.view" in point["permissions"]

    admin_headers = await login_headers(client, admin["email"], DEFAULT_PASSWORD)
    admin_points = await client.get("/api/v1/staff/salons", headers=admin_headers)
    assert admin_points.json()[0]["is_owner"] is False

    executor_headers = await login_headers(
        client, executor["email"], DEFAULT_PASSWORD
    )
    executor_points = await client.get(
        "/api/v1/staff/salons", headers=executor_headers
    )
    assert set(executor_points.json()[0]["permissions"]) == {"schedule.own", "clients.view"}


async def test_admin_sees_all_salon_appointments(client: AsyncClient) -> None:
    owner, salon, _service, _executor, _client_user, appointment = await _setup(client)
    admin = await create_staff(client, owner["headers"], salon["id"])
    admin_headers = await login_headers(client, admin["email"], DEFAULT_PASSWORD)

    day = appointment["start_time"][:10]
    schedule = await client.get(
        f"/api/v1/staff/salon/{salon['id']}/schedule",
        headers=admin_headers,
        params={"day": day},
    )
    assert schedule.status_code == 200, schedule.text
    assert appointment["id"] in [row["id"] for row in schedule.json()]


async def test_executor_sees_only_own_appointments(
    client: AsyncClient,
) -> None:
    owner, salon, service, executor_one, _client_user, appointment = await _setup(client)
    executor_two = await create_executor(client, owner["headers"], salon["id"])
    await attach_service(
        client, owner["headers"], executor_two["id"], service["id"]
    )

    headers_two = await login_headers(
        client, executor_two["email"], DEFAULT_PASSWORD
    )
    schedule = await client.get(
        f"/api/v1/staff/salon/{salon['id']}/schedule", headers=headers_two
    )
    assert schedule.status_code == 200
    assert schedule.json() == []

    # Чужой staff_id не обходит ограничение.
    forced = await client.get(
        f"/api/v1/staff/salon/{salon['id']}/schedule",
        headers=headers_two,
        params={"staff_id": executor_one["id"]},
    )
    assert forced.status_code == 200
    assert forced.json() == []


async def test_stranger_has_no_access(client: AsyncClient) -> None:
    _owner, salon, *_ = await _setup(client)
    stranger = await register(client)

    response = await client.get(
        f"/api/v1/staff/salon/{salon['id']}/schedule",
        headers=stranger["headers"],
    )
    assert response.status_code == 403


async def test_admin_cannot_manage_staff(client: AsyncClient) -> None:
    owner, salon, *_ = await _setup(client)
    admin = await create_staff(client, owner["headers"], salon["id"])
    admin_headers = await login_headers(client, admin["email"], DEFAULT_PASSWORD)

    forbidden = await client.post(
        "/api/v1/staff",
        headers=admin_headers,
        json={
            "full_name": "Second",
            "email": "second_admin@example.com",
            "phone": "+79990000022",
            "password": DEFAULT_PASSWORD,
            "salon_id": salon["id"],
            "template": "admin",
        },
    )
    assert forbidden.status_code == 403
    assert "staff.manage" in forbidden.json()["detail"]


async def test_owner_grants_and_revokes_analytics(client: AsyncClient) -> None:
    owner, salon, _service, _executor, _client_user, appointment = await _setup(client)
    admin = await create_staff(client, owner["headers"], salon["id"])
    admin_headers = await login_headers(client, admin["email"], DEFAULT_PASSWORD)
    day = appointment["start_time"][:10]

    denied = await client.get(
        f"/api/v1/staff/salon/{salon['id']}/analytics",
        headers=admin_headers,
        params={"date_from": day, "date_to": day},
    )
    assert denied.status_code == 403

    granted = await client.patch(
        f"/api/v1/staff/{admin['id']}",
        headers=owner["headers"],
        json={"permissions": sorted(set(admin["permissions"]) | {"analytics.view"})},
    )
    assert granted.status_code == 200, granted.text

    allowed = await client.get(
        f"/api/v1/staff/salon/{salon['id']}/analytics",
        headers=admin_headers,
        params={"date_from": day, "date_to": day},
    )
    assert allowed.status_code == 200, allowed.text
    assert allowed.json()["appointments_total"] == 1

    revoked = await client.patch(
        f"/api/v1/staff/{admin['id']}",
        headers=owner["headers"],
        json={"permissions": ["appointments.manage"]},
    )
    assert revoked.status_code == 200

    denied_again = await client.get(
        f"/api/v1/staff/salon/{salon['id']}/analytics",
        headers=admin_headers,
        params={"date_from": day, "date_to": day},
    )
    assert denied_again.status_code == 403


async def test_clients_list_contains_phone(client: AsyncClient) -> None:
    owner, salon, _service, _executor, client_user, _appointment = await _setup(client)

    response = await client.get(
        f"/api/v1/staff/salon/{salon['id']}/clients",
        headers=owner["headers"],
    )
    assert response.status_code == 200, response.text
    clients = response.json()
    assert len(clients) == 1
    assert clients[0]["id"] == client_user["user_id"]
    assert clients[0]["phone"] == client_user["payload"]["phone"]


async def test_executor_sees_only_own_clients(client: AsyncClient) -> None:
    owner, salon, service, _executor_one, _client_user, _appointment = await _setup(client)
    executor_two = await create_executor(client, owner["headers"], salon["id"])
    await attach_service(
        client, owner["headers"], executor_two["id"], service["id"]
    )

    headers_two = await login_headers(
        client, executor_two["email"], DEFAULT_PASSWORD
    )
    response = await client.get(
        f"/api/v1/staff/salon/{salon['id']}/clients",
        headers=headers_two,
    )
    assert response.status_code == 200
    assert response.json() == []


async def test_mark_paid_requires_permission(client: AsyncClient) -> None:
    owner, salon, _service, _executor, client_user, appointment = await _setup(client)
    admin = await create_staff(client, owner["headers"], salon["id"])
    admin_headers = await login_headers(client, admin["email"], DEFAULT_PASSWORD)

    paid = await client.patch(
        f"/api/v1/appointments/{appointment['id']}",
        headers=admin_headers,
        json={"is_paid": True},
    )
    assert paid.status_code == 200, paid.text
    assert paid.json()["is_paid"] is True

    # Клиент не может менять оплату.
    forbidden = await client.patch(
        f"/api/v1/appointments/{appointment['id']}",
        headers=client_user["headers"],
        json={"is_paid": False},
    )
    assert forbidden.status_code == 403


async def test_executor_can_read_own_appointment(client: AsyncClient) -> None:
    _owner, _salon, _service, executor, _client_user, appointment = await _setup(client)
    headers = await login_headers(client, executor["email"], DEFAULT_PASSWORD)

    response = await client.get(
        f"/api/v1/appointments/{appointment['id']}", headers=headers
    )
    assert response.status_code == 200, response.text


async def test_no_show_transition_by_admin(client: AsyncClient) -> None:
    owner, salon, _service, _executor, _client_user, appointment = await _setup(client)
    admin = await create_staff(client, owner["headers"], salon["id"])
    admin_headers = await login_headers(client, admin["email"], DEFAULT_PASSWORD)

    confirmed = await client.patch(
        f"/api/v1/appointments/{appointment['id']}",
        headers=admin_headers,
        json={"status": "confirmed"},
    )
    assert confirmed.status_code == 200

    no_show = await client.patch(
        f"/api/v1/appointments/{appointment['id']}",
        headers=admin_headers,
        json={"status": "no_show"},
    )
    assert no_show.status_code == 200, no_show.text
    assert no_show.json()["status"] == "no_show"


async def test_owner_cannot_be_removed(client: AsyncClient) -> None:
    owner, salon, *_ = await _setup(client)
    staff_list = (
        await client.get(
            "/api/v1/staff",
            headers=owner["headers"],
            params={"salon_id": salon["id"]},
        )
    ).json()
    owner_row = next(
        row for row in staff_list if row["user_id"] == owner["user_id"]
    )

    remove = await client.delete(
        f"/api/v1/staff/{owner_row['id']}", headers=owner["headers"]
    )
    assert remove.status_code == 409

    deactivate = await client.patch(
        f"/api/v1/staff/{owner_row['id']}",
        headers=owner["headers"],
        json={"is_active": False},
    )
    assert deactivate.status_code == 409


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
    emails = [row["user"]["email"] for row in listing.json()]
    assert admin["email"] not in emails
