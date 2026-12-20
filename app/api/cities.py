"""HTTP-роутер городов.

ДОБАВЛЕНО 20.12.2026 (Фаза 1 MVP): первый шаг каталога у клиента —
выбор города. Список публичный, кэшируется браузером (данные меняются
редко).
"""

from typing import Annotated

from fastapi import APIRouter, Query

from app.crud.city import list_cities
from app.dependencies import DbSession
from app.models.city import City
from app.schemas import CityRead

router = APIRouter(prefix="/cities", tags=["cities"])


@router.get(
    "",
    response_model=list[CityRead],
    summary="Список городов",
)
async def get_cities(
    db: DbSession,
    include_inactive: Annotated[
        bool,
        Query(description="Показывать скрытые города (для админки)"),
    ] = False,
) -> list[City]:
    """Города по алфавиту.

    По умолчанию только опубликованные — их видит клиент в каталоге.
    """
    cities = await list_cities(db, active_only=not include_inactive)
    return list(cities)


__all__ = ["router"]
