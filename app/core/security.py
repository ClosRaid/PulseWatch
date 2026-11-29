import asyncio
import secrets
import uuid
from datetime import UTC, datetime, timedelta

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

from app.core.config import get_settings
from app.core.exceptions import InvalidTokenError, TokenExpiredError

_ALGORITHM = "HS256"
_hasher = PasswordHasher()
_dummy_hash: str | None = None
_dummy_lock = asyncio.Lock()


def _hash_password_sync(password: str) -> str:
    return _hasher.hash(password)


def _verify_password_sync(password: str, password_hash: str) -> bool:
    try:
        return _hasher.verify(password_hash, password)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


async def hash_password(password: str) -> str:
    return await asyncio.to_thread(_hash_password_sync, password)


async def verify_password(password: str, password_hash: str) -> bool:
    return await asyncio.to_thread(_verify_password_sync, password, password_hash)


async def dummy_password_hash() -> str:
    global _dummy_hash
    if _dummy_hash is not None:
        return _dummy_hash
    async with _dummy_lock:
        if _dummy_hash is None:
            _dummy_hash = await hash_password(secrets.token_urlsafe(32))
        return _dummy_hash


def create_access_token(
    user_id: uuid.UUID,
    *,
    expires_delta: timedelta | None = None,
) -> str:
    settings = get_settings()
    if expires_delta is None:
        expires_delta = timedelta(minutes=settings.access_token_expire_minutes)
    payload = {
        "sub": str(user_id),
        "exp": datetime.now(UTC) + expires_delta,
    }
    return jwt.encode(
        payload,
        settings.jwt_secret.get_secret_value(),
        algorithm=_ALGORITHM,
    )


def decode_access_token(token: str) -> uuid.UUID:
    settings = get_settings()
    try:
        payload = jwt.decode(
            token,
            settings.jwt_secret.get_secret_value(),
            algorithms=[_ALGORITHM],
        )
    except jwt.ExpiredSignatureError as exc:
        raise TokenExpiredError from exc
    except jwt.InvalidTokenError as exc:
        raise InvalidTokenError from exc

    subject = payload.get("sub")
    if not isinstance(subject, str):
        raise InvalidTokenError
    try:
        return uuid.UUID(subject)
    except ValueError as exc:
        raise InvalidTokenError from exc
