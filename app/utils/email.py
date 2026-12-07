"""Отправка писем через SMTP.

ДОБАВЛЕНО 26.11.2026 (доведение до MVP): файл был пустым, а напоминания
клиентам — обязательная функция для CRM записи.

Модуль намеренно не падает при ошибке отправки: уведомление — побочный
эффект, он не должен ломать создание/изменение записи. Ошибка логируется и
возвращается как результат отправки (см. NotificationResult).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from email.message import EmailMessage

import aiosmtplib

from app.config import settings

logger = logging.getLogger(__name__)


@dataclass(slots=True)
class NotificationResult:
    """Результат попытки отправки уведомления."""

    sent: bool
    channel: str
    detail: str = ""

    @property
    def ok(self) -> bool:
        return self.sent


def is_email_configured() -> bool:
    """Настроен ли SMTP (иначе отправку пропускаем без ошибок)."""
    return bool(settings.SMTP_HOST)


async def send_email(
    to: str,
    subject: str,
    body: str,
    *,
    html: str | None = None,
) -> NotificationResult:
    """Отправляет письмо через SMTP.

    Возвращает NotificationResult: при выключенных уведомлениях или
    незаполненном SMTP письмо не отправляется, но исключения не бросается.
    """
    if not settings.NOTIFICATIONS_ENABLED:
        logger.debug("Notifications are disabled, skipping email to %s", to)
        return NotificationResult(False, "email", "notifications disabled")

    if not is_email_configured():
        logger.warning(
            "SMTP is not configured, cannot send email to %s", to
        )
        return NotificationResult(False, "email", "smtp not configured")

    message = EmailMessage()
    message["From"] = settings.SMTP_FROM
    message["To"] = to
    message["Subject"] = subject
    message.set_content(body)
    if html:
        message.add_alternative(html, subtype="html")

    try:
        await aiosmtplib.send(
            message,
            hostname=settings.SMTP_HOST,
            port=settings.SMTP_PORT,
            username=settings.SMTP_USER or None,
            password=settings.SMTP_PASSWORD or None,
            start_tls=settings.SMTP_STARTTLS,
            timeout=settings.SMTP_TIMEOUT_SECONDS,
        )
    except Exception as exc:  # noqa: BLE001 — уведомление не должно ронять job
        logger.error("Failed to send email to %s: %s", to, exc)
        return NotificationResult(False, "email", str(exc))

    logger.info("Email sent to %s: %s", to, subject)
    return NotificationResult(True, "email")


__all__ = ["NotificationResult", "is_email_configured", "send_email"]
