"""Отправка сообщений в Telegram через Bot API.

ДОБАВЛЕНО 26.11.2026 (доведение до MVP): напоминания клиенту можно
дублировать в Telegram, если у пользователя заполнен telegram_chat_id.

Как привязать чат: пользователь пишет боту /start, бот узнаёт chat_id
(в MVP — вручную через админку/скрипт, см. roadmap).
"""

from __future__ import annotations

import logging
from typing import Any

import httpx

from app.config import settings

logger = logging.getLogger(__name__)


def is_telegram_configured() -> bool:
    """Настроен ли Telegram-бот."""
    return bool(settings.TELEGRAM_ENABLED and settings.TELEGRAM_BOT_TOKEN)


async def send_telegram_message(
    chat_id: str,
    text: str,
) -> bool:
    """Отправляет текст в чат. Возвращает True при успехе.

    Ошибки не пробрасываются: напоминание — вспомогательный канал.
    """
    if not is_telegram_configured():
        logger.debug("Telegram is not configured, skipping message to %s", chat_id)
        return False

    url = (
        f"{settings.TELEGRAM_API_URL.rstrip('/')}"
        f"/bot{settings.TELEGRAM_BOT_TOKEN}/sendMessage"
    )
    payload: dict[str, Any] = {
        "chat_id": chat_id,
        "text": text,
        "disable_web_page_preview": True,
    }

    try:
        async with httpx.AsyncClient(
            timeout=settings.TELEGRAM_TIMEOUT_SECONDS
        ) as client:
            response = await client.post(url, json=payload)
            response.raise_for_status()
            data = response.json()
    except Exception as exc:  # noqa: BLE001 — канал не должен ронять job
        logger.error("Failed to send Telegram message to %s: %s", chat_id, exc)
        return False

    if not data.get("ok"):
        logger.error(
            "Telegram API returned an error for chat %s: %s",
            chat_id,
            data.get("description"),
        )
        return False

    logger.info("Telegram message sent to chat %s", chat_id)
    return True


__all__ = ["is_telegram_configured", "send_telegram_message"]
