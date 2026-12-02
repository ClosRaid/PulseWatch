from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
COMPOSE = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
ENV_EXAMPLE = (ROOT / ".env.example").read_text(encoding="utf-8")


def test_compose_requires_explicit_database_password_and_jwt_secret():
    assert "${POSTGRES_PASSWORD:?Set POSTGRES_PASSWORD in the root .env file}" in COMPOSE
    assert "${JWT_SECRET:?Set JWT_SECRET in the root .env file}" in COMPOSE
    assert "local-development-secret" not in COMPOSE


def test_host_published_ports_are_bound_to_loopback_by_default():
    assert '"127.0.0.1:${POSTGRES_PORT:-5432}:5432"' in COMPOSE
    assert '"127.0.0.1:${API_PORT:-8000}:8000"' in COMPOSE
    assert '"127.0.0.1:${FRONTEND_PORT:-5173}:80"' in COMPOSE


def test_env_example_does_not_ship_preconfigured_secrets():
    values = dict(
        line.split("=", 1)
        for line in ENV_EXAMPLE.splitlines()
        if "=" in line and not line.lstrip().startswith("#")
    )
    assert values["POSTGRES_PASSWORD"] == ""
    assert values["JWT_SECRET"] == ""
