$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

Write-Host "Starting PostgreSQL and waiting until it is healthy..."
docker compose up -d --wait postgres
if ($LASTEXITCODE -ne 0) {
    throw "PostgreSQL container did not start. Check Docker Desktop and docker compose logs postgres."
}

Write-Host "Applying Alembic migrations..."
alembic upgrade head
if ($LASTEXITCODE -ne 0) {
    throw "Alembic failed. Verify POSTGRES_HOST=localhost and POSTGRES_PORT=5432 in .env, then check docker compose logs postgres."
}

Write-Host "Database migrations completed."
