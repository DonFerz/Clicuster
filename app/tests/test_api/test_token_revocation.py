"""Тесты отзыва токенов.

ДОБАВЛЕНО 26.11.2026 (доведение до MVP): проверяем, что смена пароля,
«выход на всех устройствах» и блокировка пользователя мгновенно
инвалидируют ранее выданные access/refresh-токены.
"""

from __future__ import annotations

from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.enums import UserRole
from app.tests.utils import (
    DEFAULT_PASSWORD,
    login,
    register,
    set_user_role,
)


async def test_logout_revokes_current_token(client: AsyncClient) -> None:
    data = await register(client)
    headers = data["headers"]

    assert (await client.get("/api/v1/users/me", headers=headers)).status_code == 200

    response = await client.post("/api/v1/auth/logout", headers=headers)
    assert response.status_code == 204

    # тот же токен больше не работает
    stale = await client.get("/api/v1/users/me", headers=headers)
    assert stale.status_code == 401
    assert "revoked" in stale.json()["detail"].lower()

    # refresh-токен тоже отозван
    refreshed = await client.post(
        "/api/v1/auth/refresh",
        json={"refresh_token": data["refresh_token"]},
    )
    assert refreshed.status_code == 401


async def test_logout_then_login_works(client: AsyncClient) -> None:
    data = await register(client)
    await client.post("/api/v1/auth/logout", headers=data["headers"])

    response = await login(client, data["payload"]["email"], DEFAULT_PASSWORD)
    assert response.status_code == 200
    token = response.json()["access_token"]
    me = await client.get(
        "/api/v1/users/me", headers={"Authorization": f"Bearer {token}"}
    )
    assert me.status_code == 200


async def test_old_token_revoked_after_password_change(
    client: AsyncClient,
) -> None:
    data = await register(client)
    old_headers = data["headers"]

    changed = await client.post(
        "/api/v1/users/me/password",
        headers=old_headers,
        json={
            "current_password": DEFAULT_PASSWORD,
            "new_password": "AnotherPass123",
        },
    )
    assert changed.status_code == 200

    assert (
        await client.get("/api/v1/users/me", headers=old_headers)
    ).status_code == 401

    # второй старый токен (refresh) тоже не работает
    assert (
        await client.post(
            "/api/v1/auth/refresh",
            json={"refresh_token": data["refresh_token"]},
        )
    ).status_code == 401


async def test_admin_block_revokes_tokens_immediately(
    client: AsyncClient,
    db_session: AsyncSession,
) -> None:
    victim = await register(client)
    admin = await register(client)
    await set_user_role(db_session, admin["user_id"], UserRole.ADMIN)

    # до блокировки токен работает
    assert (
        await client.get("/api/v1/users/me", headers=victim["headers"])
    ).status_code == 200

    blocked = await client.patch(
        f"/api/v1/users/{victim['user_id']}",
        headers=admin["headers"],
        json={"is_active": False},
    )
    assert blocked.status_code == 200, blocked.text
    assert blocked.json()["is_active"] is False

    # сразу после блокировки старый токен недействителен
    stale = await client.get("/api/v1/users/me", headers=victim["headers"])
    assert stale.status_code == 401


async def test_unblock_allows_login_again(
    client: AsyncClient,
    db_session: AsyncSession,
) -> None:
    victim = await register(client)
    admin = await register(client)
    await set_user_role(db_session, admin["user_id"], UserRole.ADMIN)

    await client.patch(
        f"/api/v1/users/{victim['user_id']}",
        headers=admin["headers"],
        json={"is_active": False},
    )
    assert (
        await login(client, victim["payload"]["email"], DEFAULT_PASSWORD)
    ).status_code == 401

    await client.patch(
        f"/api/v1/users/{victim['user_id']}",
        headers=admin["headers"],
        json={"is_active": True},
    )
    response = await login(client, victim["payload"]["email"], DEFAULT_PASSWORD)
    assert response.status_code == 200
