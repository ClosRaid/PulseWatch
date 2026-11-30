# PulseWatch

Сервис мониторинга доступности сайтов и API.

## Быстрый запуск через Docker Compose

Требуется установленный Docker Desktop с поддержкой Docker Compose.

Из корневой папки проекта (там, где находится `docker-compose.yml`) выполни:

```bash
docker compose up -d
```

Compose соберёт frontend и backend, запустит PostgreSQL, применит миграции Alembic, поднимет API, фоновый Worker и frontend.

Открой:

- Frontend: http://localhost:5173
- Swagger API: http://localhost:8000/docs
- Health check: http://localhost:8000/api/v1/health

Остановка:

```bash
docker compose down
```

Просмотр логов всех сервисов:

```bash
docker compose logs -f
```

Логи конкретного сервиса:

```bash
docker compose logs -f frontend
docker compose logs -f api
docker compose logs -f worker
docker compose logs -f postgres
```

Пересборка после изменения исходного кода:

```bash
docker compose up -d --build
```

Данные PostgreSQL сохраняются в Docker volume `postgres_data` и не удаляются при обычном `docker compose down`. Для полного удаления данных БД потребуется отдельная команда `docker compose down -v`.

### Переменные окружения

Для локального MVP Compose имеет безопасные для локальной разработки значения по умолчанию, поэтому `.env` не обязателен. Чтобы задать собственные параметры, скопируй `.env.example` в `.env` и измени значения.

Перед развёртыванием вне локальной машины обязательно задай собственные `POSTGRES_PASSWORD` и `JWT_SECRET` (не менее 32 символов). Значение JWT по умолчанию предназначено только для локального запуска.

## Как frontend обращается к API

В Docker frontend отдаётся Nginx. Браузер отправляет API-запросы на тот же origin (`http://localhost:5173/api/...`), а Nginx проксирует их во внутренний сервис `api:8000`.

Это устраняет междоменные запросы между `localhost:5173` и `localhost:8000` в Docker-режиме. В режиме локальной разработки через Vite frontend использует `frontend/.env.local` с адресом `http://localhost:8000/api/v1`; FastAPI разрешает origins `http://localhost:5173` и `http://127.0.0.1:5173`.

## Локальная разработка без Docker

### Backend

Установи зависимости Python и настрой `.env`:

```bash
pip install -r requirements.txt
alembic upgrade head
uvicorn app.main:app --reload
```

Для локального backend в `.env` укажи параметры подключения к PostgreSQL, доступной с хоста (`POSTGRES_HOST=localhost`, `POSTGRES_PORT=5432`).

### Frontend

```bash
cd frontend
npm ci
```

Создай `frontend/.env.local` на основе `frontend/.env.example`, затем:

```bash
npm run dev
```

Открой http://localhost:5173.

## Авторизация

Пароль хранится на backend в виде хеша Argon2id. Клиент получает JWT access token.

- `POST /api/v1/auth/register` — регистрация
- `POST /api/v1/auth/login` — вход, в ответе `access_token`
- `GET /api/v1/auth/me` — текущий пользователь, заголовок `Authorization: Bearer <access_token>`

Frontend хранит access token в `localStorage`; пароль не сохраняется на клиенте и не запрашивается из API.

## Миграции Alembic

При запуске контейнера `api` миграции автоматически выполняются командой `alembic upgrade head` до запуска Uvicorn. Для ручного запуска:

```bash
docker compose exec api alembic upgrade head
```

## Тесты

```bash
pip install -r requirements-dev.txt
pytest
```
