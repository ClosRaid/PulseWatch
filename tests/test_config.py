from app.core.config import get_settings


def test_database_url_uses_async_driver_and_environment():
    get_settings.cache_clear()
    settings = get_settings()

    assert settings.database_url.startswith("postgresql+asyncpg://")
    assert "pulsewatch:test-password@localhost:5432/pulsewatch" in settings.database_url
    assert settings.api_v1_prefix == "/api/v1"
