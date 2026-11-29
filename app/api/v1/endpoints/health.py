import logging
from typing import Literal

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_session
from app.schemas.health import HealthResponse

router = APIRouter(tags=["health"])
logger = logging.getLogger(__name__)


@router.get(
    "/health",
    response_model=HealthResponse,
    responses={503: {"model": HealthResponse}},
)
async def health(
    session: AsyncSession = Depends(get_session),
) -> HealthResponse | JSONResponse:
    database: Literal["up", "down"] = "up"
    try:
        await session.execute(text("SELECT 1"))
    except Exception as exc:
        logger.warning("Database health check failed: %s", type(exc).__name__)
        database = "down"

    payload = HealthResponse(
        status="ok" if database == "up" else "degraded",
        database=database,
    )
    if database == "down":
        return JSONResponse(status_code=503, content=payload.model_dump())
    return payload
