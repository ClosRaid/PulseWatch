import uuid
from datetime import UTC, datetime, timedelta

import jwt
import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.core.config import get_settings
from app.core.exceptions import EmailAlreadyRegisteredError
from app.core.security import (
    create_access_token,
    decode_access_token,
    hash_password,
    verify_password,
)
from app.db.session import get_session
from app.main import app
from app.models import Base, User
from app.repositories.user import UserRepository

REGISTER_URL = "/api/v1/auth/register"
LOGIN_URL = "/api/v1/auth/login"
ME_URL = "/api/v1/auth/me"
PASSWORD = "correct-horse-battery"


@pytest_asyncio.fixture
async def session_factory():
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        poolclass=StaticPool,
    )
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield async_sessionmaker(engine, expire_on_commit=False)
    await engine.dispose()


@pytest_asyncio.fixture
async def client(session_factory):
    async def _get_session():
        async with session_factory() as session:
            yield session

    app.dependency_overrides[get_session] = _get_session
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
        ) as test_client:
            yield test_client
    finally:
        app.dependency_overrides.clear()


async def _register(client: AsyncClient, email: str, password: str = PASSWORD):
    return await client.post(REGISTER_URL, json={"email": email, "password": password})


async def _login_token(client: AsyncClient, email: str, password: str = PASSWORD) -> str:
    response = await client.post(LOGIN_URL, json={"email": email, "password": password})
    assert response.status_code == 200
    return response.json()["access_token"]


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _encode(payload: dict, secret: str | None = None) -> str:
    key = secret or get_settings().jwt_secret.get_secret_value()
    return jwt.encode(payload, key, algorithm="HS256")


# --- хеширование паролей -----------------------------------------------------


async def test_password_hash_is_argon2id_and_verifiable():
    password_hash = await hash_password(PASSWORD)

    assert password_hash.startswith("$argon2id$")
    assert PASSWORD not in password_hash
    assert await verify_password(PASSWORD, password_hash) is True
    assert await verify_password("wrong-password", password_hash) is False


# --- регистрация -------------------------------------------------------------


async def test_register_creates_user_without_exposing_password(client):
    response = await _register(client, "User@Example.com")

    assert response.status_code == 201
    body = response.json()
    assert body["email"] == "user@example.com"
    assert uuid.UUID(body["id"])
    assert body["created_at"]
    assert "password" not in body
    assert "password_hash" not in body


async def test_register_stores_only_password_hash(client, session_factory):
    await _register(client, "hash@example.com")

    async with session_factory() as session:
        user = (
            await session.execute(select(User).where(User.email == "hash@example.com"))
        ).scalar_one()

    assert user.password_hash != PASSWORD
    assert user.password_hash.startswith("$argon2id$")
    assert PASSWORD not in user.password_hash


async def test_register_duplicate_email_returns_409(client):
    assert (await _register(client, "dup@example.com")).status_code == 201

    response = await _register(client, "dup@example.com")

    assert response.status_code == 409
    assert response.json()["detail"] == "Email is already registered"


async def test_register_duplicate_email_is_case_insensitive(client):
    assert (await _register(client, "case@example.com")).status_code == 201

    response = await _register(client, "CASE@Example.COM")

    assert response.status_code == 409


async def test_repository_maps_unique_violation_to_domain_error(session_factory):
    async with session_factory() as session:
        repo = UserRepository(session)
        await repo.create(email="race@example.com", password_hash="hash-1")
        await session.commit()

    async with session_factory() as session:
        repo = UserRepository(session)
        with pytest.raises(EmailAlreadyRegisteredError):
            await repo.create(email="race@example.com", password_hash="hash-2")


async def test_register_rejects_short_password(client):
    response = await _register(client, "short@example.com", password="short")

    assert response.status_code == 422


async def test_register_rejects_invalid_email(client):
    response = await _register(client, "not-an-email")

    assert response.status_code == 422


# --- вход в систему ----------------------------------------------------------


async def test_login_returns_bearer_access_token(client):
    registered = (await _register(client, "login@example.com")).json()

    response = await client.post(
        LOGIN_URL, json={"email": "login@example.com", "password": PASSWORD}
    )

    assert response.status_code == 200
    body = response.json()
    assert body["token_type"] == "bearer"
    assert str(decode_access_token(body["access_token"])) == registered["id"]


async def test_login_is_case_insensitive_for_email(client):
    await _register(client, "mixed@example.com")

    response = await client.post(
        LOGIN_URL, json={"email": "MIXED@example.com", "password": PASSWORD}
    )

    assert response.status_code == 200


async def test_login_with_wrong_password_returns_401(client):
    await _register(client, "wrongpass@example.com")

    response = await client.post(
        LOGIN_URL, json={"email": "wrongpass@example.com", "password": "bad-password"}
    )

    assert response.status_code == 401
    assert response.json()["detail"] == "Invalid email or password"
    assert response.headers["www-authenticate"] == "Bearer"


async def test_login_with_unknown_email_returns_same_error_as_wrong_password(client):
    response = await client.post(
        LOGIN_URL, json={"email": "nobody@example.com", "password": PASSWORD}
    )

    assert response.status_code == 401
    assert response.json()["detail"] == "Invalid email or password"


# --- текущий пользователь и защищённые маршруты -----------------------------


async def test_me_returns_current_user(client):
    registered = (await _register(client, "me@example.com")).json()
    token = await _login_token(client, "me@example.com")

    response = await client.get(ME_URL, headers=_bearer(token))

    assert response.status_code == 200
    body = response.json()
    assert body["id"] == registered["id"]
    assert body["email"] == "me@example.com"
    assert "password_hash" not in body


async def test_me_without_token_returns_401(client):
    response = await client.get(ME_URL)

    assert response.status_code == 401
    assert response.json()["detail"] == "Not authenticated"
    assert response.headers["www-authenticate"] == "Bearer"


async def test_me_with_non_bearer_scheme_returns_401(client):
    response = await client.get(ME_URL, headers={"Authorization": "Basic dXNlcjpwYXNz"})

    assert response.status_code == 401


async def test_me_with_expired_token_returns_401(client):
    registered = (await _register(client, "expired@example.com")).json()
    token = create_access_token(
        uuid.UUID(registered["id"]), expires_delta=timedelta(seconds=-60)
    )

    response = await client.get(ME_URL, headers=_bearer(token))

    assert response.status_code == 401
    assert response.json()["detail"] == "Token has expired"


async def test_me_with_malformed_token_returns_401(client):
    response = await client.get(ME_URL, headers=_bearer("not.a.jwt"))

    assert response.status_code == 401
    assert response.json()["detail"] == "Invalid token"


async def test_me_with_token_signed_by_other_secret_returns_401(client):
    registered = (await _register(client, "forged@example.com")).json()
    token = _encode(
        {
            "sub": registered["id"],
            "exp": datetime.now(UTC) + timedelta(minutes=5),
        },
        secret="another-secret-value-that-is-long-enough-123",
    )

    response = await client.get(ME_URL, headers=_bearer(token))

    assert response.status_code == 401
    assert response.json()["detail"] == "Invalid token"


async def test_me_with_token_without_subject_returns_401(client):
    token = _encode({"exp": datetime.now(UTC) + timedelta(minutes=5)})

    response = await client.get(ME_URL, headers=_bearer(token))

    assert response.status_code == 401
    assert response.json()["detail"] == "Invalid token"


async def test_me_with_non_uuid_subject_returns_401(client):
    token = _encode({"sub": "not-a-uuid", "exp": datetime.now(UTC) + timedelta(minutes=5)})

    response = await client.get(ME_URL, headers=_bearer(token))

    assert response.status_code == 401
    assert response.json()["detail"] == "Invalid token"


async def test_me_with_token_of_nonexistent_user_returns_401(client):
    token = create_access_token(uuid.uuid4())

    response = await client.get(ME_URL, headers=_bearer(token))

    assert response.status_code == 401
    assert response.json()["detail"] == "Invalid token"


async def test_users_only_see_their_own_data(client):
    user_a = (await _register(client, "a@example.com")).json()
    user_b = (await _register(client, "b@example.com")).json()
    token_a = await _login_token(client, "a@example.com")
    token_b = await _login_token(client, "b@example.com")

    me_a = (await client.get(ME_URL, headers=_bearer(token_a))).json()
    me_b = (await client.get(ME_URL, headers=_bearer(token_b))).json()

    assert me_a["id"] == user_a["id"]
    assert me_b["id"] == user_b["id"]
    assert me_a["id"] != me_b["id"]
    assert me_a["email"] == "a@example.com"
    assert me_b["email"] == "b@example.com"


async def test_openapi_contains_auth_endpoints(client):
    response = await client.get("/openapi.json")

    paths = response.json()["paths"]
    assert "/api/v1/auth/register" in paths
    assert "/api/v1/auth/login" in paths
    assert "/api/v1/auth/me" in paths
