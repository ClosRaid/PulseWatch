# PulseWatch

Сервис мониторинга доступности сайтов и API.

## Запуск

1. Скопируйте `.env.example` в `.env`, задайте локальный пароль PostgreSQL и длинный `JWT_SECRET`. Файл `.env` в репозиторий не входит.
2. Запустите приложение и базу:

```bash
docker compose up --build
```

3. Откройте Swagger UI: http://localhost:8000/docs
4. Проверьте состояние: http://localhost:8000/api/v1/health

Контейнер API подключается к PostgreSQL по имени сервиса `postgres`. Для команд с хоста `.env` указывает `POSTGRES_HOST=localhost` и порт `5432`.

## Миграции Alembic

**Важно:** команда `alembic upgrade head`, запущенная из Windows/PowerShell, подключается к PostgreSQL на `localhost:5432` (настройки в `.env`). Если PostgreSQL не запущен или порт не слушается, возникает `ConnectionRefusedError: [WinError 1225]`. Это ошибка подключения, а не ошибка миграции.

### Вариант 1 — PostgreSQL в Docker, Alembic с Windows

Из корня проекта, где находится `docker-compose.yml`:

```powershell
docker compose up -d --wait postgres
alembic upgrade head
```

`--wait` дождётся готовности контейнера PostgreSQL. Для запуска команд с хоста в `.env` должны быть `POSTGRES_HOST=localhost` и `POSTGRES_PORT=5432`.

Если порт `5432` занят локальным PostgreSQL, остановите локальную службу или согласованно измените внешний порт в `.env` и `docker-compose.yml`.

### Вариант 2 — миграция внутри Docker

```powershell
docker compose up -d --wait postgres
docker compose up -d --build api
docker compose exec api alembic upgrade head
```

Внутри контейнера API адрес базы должен быть `POSTGRES_HOST=postgres` и `POSTGRES_PORT=5432` (это уже задано в `docker-compose.yml`).

### Создание миграции

После изменения моделей:

```powershell
alembic revision --autogenerate -m "message"
alembic upgrade head
```

URL базы Alembic берёт из переменных окружения через `app.core.config`, а не из `alembic.ini`.

## Авторизация

Пароль хранится как хеш Argon2id. Клиент получает JWT access token.

- `POST /api/v1/auth/register` — регистрация
- `POST /api/v1/auth/login` — вход, в ответе `access_token`
- `GET /api/v1/auth/me` — текущий пользователь, заголовок `Authorization: Bearer <access_token>`

Перед первым запуском API примените миграции: `alembic upgrade head` или `docker compose exec api alembic upgrade head`.

## Тесты

```bash
pip install -r requirements-dev.txt
pytest
```
