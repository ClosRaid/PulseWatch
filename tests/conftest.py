import os

os.environ["POSTGRES_USER"] = "pulsewatch"
os.environ["POSTGRES_PASSWORD"] = "test-password"
os.environ["POSTGRES_DB"] = "pulsewatch"
os.environ["POSTGRES_HOST"] = "localhost"
os.environ["POSTGRES_PORT"] = "5432"
os.environ["LOG_LEVEL"] = "WARNING"
os.environ["APP_ENV"] = "test"
os.environ["JWT_SECRET"] = "test-jwt-secret-value-with-enough-length"
os.environ["ACCESS_TOKEN_EXPIRE_MINUTES"] = "30"
