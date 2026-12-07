"""
Логика аутентификации: проверка пароля, регистрация, выдача токенов.

АКТУАЛЬНО на 26.11.2026:
  • хеширование паролей больше не зависит от passlib (см. app/core/security.py);
  • при регистрации по-прежнему проверяется уникальность email, а гонка
    двух одновременных регистраций превращается в 409 (IntegrityError);
  • добавлен комментарий о фиктивной проверке пароля — она нужна, чтобы
    время ответа не зависело от существования email (защита от enumeration).
"""

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.core.exceptions import AuthenticationError, ConflictError
from app.core.security import (
    create_access_token,
    create_refresh_token,
    hash_password,
    needs_rehash,
    verify_password,
)
from app.crud.user import (
    bump_token_version,
    create_user,
    get_user_by_email,
    set_user_password,
)
from app.models.user import User
from app.schemas.auth import TokenPair
from app.schemas.user import PasswordChange, UserCreate

# Фиктивный хеш, чтобы время ответа не зависело от существования email.
# Считается один раз при импорте модуля.
_DUMMY_HASH: str = hash_password("dummy-password-for-timing-protection")


async def authenticate_user(
    database: AsyncSession,
    email: str,
    password: str,
) -> User:
    """Проверяет email и пароль."""

    user = await get_user_by_email(database, email)

    if user is None:
        # Фиктивная проверка, чтобы время ответа не выдавало отсутствие email.
        verify_password(password, _DUMMY_HASH)
        raise AuthenticationError("Invalid email or password")

    if not verify_password(password, user.hashed_password):
        raise AuthenticationError("Invalid email or password")

    if not user.is_active:
        raise AuthenticationError("Invalid email or password")

    if needs_rehash(user.hashed_password):
        await set_user_password(database, user, hash_password(password))

    return user


async def register_user(database: AsyncSession, data: UserCreate) -> User:
    """Регистрирует нового пользователя."""

    existing_email = await get_user_by_email(database, data.email)
    if existing_email is not None:
        raise ConflictError("Email already registered")

    try:
        user = await create_user(database, data)
    except IntegrityError as exc:
        raise ConflictError("Email already registered") from exc

    return user


def issue_tokens(user: User) -> TokenPair:
    """Выдаёт пару access + refresh токенов для пользователя.

    ОБНОВЛЕНО 26.11.2026: в токен кладётся token_version (claim "ver").
    Благодаря этому смена пароля или блокировка мгновенно инвалидируют
    уже выданные токены (см. app/dependencies/auth.py).
    """
    if not user.is_active:
        raise AuthenticationError("User is not active")

    token_data = {"sub": str(user.id), "ver": user.token_version}

    access_token = create_access_token(token_data)
    refresh_token = create_refresh_token(token_data)

    expires_in = settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60

    return TokenPair(
        access_token=access_token,
        refresh_token=refresh_token,
        expires_in=expires_in,
    )


async def change_password(
    database: AsyncSession,
    user: User,
    data: PasswordChange,
) -> TokenPair:
    """Меняет пароль после проверки текущего и отзывает старые токены.

    ОБНОВЛЕНО 26.11.2026: после успешной смены пароля token_version
    увеличивается, поэтому сессии на других устройствах разлогиниваются.
    Возвращается новая пара токенов, чтобы текущий клиент остался в системе.
    """

    if not verify_password(data.current_password, user.hashed_password):
        raise AuthenticationError("Invalid current password")

    user = await set_user_password(
        database,
        user,
        hash_password(data.new_password),
    )
    user = await bump_token_version(database, user)
    return issue_tokens(user)


async def logout_all_sessions(
    database: AsyncSession,
    user: User,
) -> None:
    """«Выйти на всех устройствах»: отзывает все выданные токены.

    ДОБАВЛЕНО 26.11.2026. Реализовано через token_version, без хранения
    списка токенов.
    """
    await bump_token_version(database, user)


__all__ = [
    "authenticate_user",
    "change_password",
    "issue_tokens",
    "logout_all_sessions",
    "register_user",
]
