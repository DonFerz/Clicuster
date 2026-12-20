"""Тесты справочника городов и фильтра каталога по городу.

ДОБАВЛЕНО 20.12.2026 (Фаза 1 MVP).
"""

from __future__ import annotations

from httpx import AsyncClient

from app.tests.utils import create_salon, register


async def test_cities_seeded(client: AsyncClient) -> None:
    """Миграция засевает 7 городов, список публичный."""
    response = await client.get("/api/v1/cities")
    assert response.status_code == 200, response.text
    names = [city["name"] for city in response.json()]
    assert names == sorted(names)  # по алфавиту
    for expected in (
        "Москва",
        "Санкт-Петербург",
        "Екатеринбург",
        "Новосибирск",
        "Казань",
        "Волгоград",
        "Волжский",
    ):
        assert expected in names


async def test_salon_filtered_by_city(client: AsyncClient) -> None:
    owner = await register(client)
    cities = (await client.get("/api/v1/cities")).json()
    moscow = next(c for c in cities if c["name"] == "Москва")
    kazan = next(c for c in cities if c["name"] == "Казань")

    msk_salon = await create_salon(
        client, owner["headers"], name="Москва Барбер", city_id=moscow["id"]
    )
    kzn_salon = await create_salon(
        client, owner["headers"], name="Казань Барбер", city_id=kazan["id"]
    )

    response = await client.get(
        "/api/v1/salons", params={"city_id": moscow["id"]}
    )
    assert response.status_code == 200
    ids = [salon["id"] for salon in response.json()]
    assert msk_salon["id"] in ids
    assert kzn_salon["id"] not in ids
    assert response.headers["X-Total-Count"] == "1"


async def test_salon_search_by_name(client: AsyncClient) -> None:
    owner = await register(client)
    await create_salon(client, owner["headers"], name="Барбершоп на Мира")
    await create_salon(client, owner["headers"], name="Студия красоты")

    response = await client.get("/api/v1/salons", params={"q": "барбер"})
    assert response.status_code == 200
    names = [salon["name"] for salon in response.json()]
    assert names == ["Барбершоп на Мира"]


async def test_salon_with_unknown_city_rejected(client: AsyncClient) -> None:
    owner = await register(client)
    response = await client.post(
        "/api/v1/salons",
        headers=owner["headers"],
        json={
            "name": "Фантом",
            "type": "barbershop",
            "city_id": 999999,
        },
    )
    assert response.status_code == 422
