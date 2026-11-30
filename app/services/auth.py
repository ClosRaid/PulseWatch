from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import (
    EmailAlreadyRegisteredError,
    InvalidCredentialsError,
    InvalidTokenError,
)
from app.core.security import (
    create_access_token,
    decode_access_token,
    dummy_password_hash,
    hash_password,
    verify_password,
)
from app.models.user import User
from app.repositories.user import UserRepository


class AuthService:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session
        self._users = UserRepository(session)

    async def register(self, *, email: str, password: str) -> User:
        if await self._users.get_by_email(email) is not None:
            raise EmailAlreadyRegisteredError
        password_hash = await hash_password(password)
        user = await self._users.create(email=email, password_hash=password_hash)
        await self._session.commit()
        return user

    async def authenticate(self, *, email: str, password: str) -> User:
        user = await self._users.get_by_email(email)
        # Хеш проверяется даже для неизвестного адреса, чтобы время ответа не позволяло
        # определить, существует ли учётная запись.
        password_hash = user.password_hash if user else await dummy_password_hash()
        is_valid = await verify_password(password, password_hash)
        if user is None or not is_valid:
            raise InvalidCredentialsError
        return user

    def issue_access_token(self, user: User) -> str:
        return create_access_token(user.id)

    async def get_user_by_token(self, token: str) -> User:
        user_id = decode_access_token(token)
        user = await self._users.get_by_id(user_id)
        if user is None:
            raise InvalidTokenError
        return user
