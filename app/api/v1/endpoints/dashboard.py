from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import CurrentUser
from app.db.session import get_session
from app.repositories.analytics import AnalyticsRepository
from app.schemas.analytics import DashboardRead

router = APIRouter(tags=["dashboard"])


@router.get("/dashboard", response_model=DashboardRead)
async def get_dashboard(
    current_user: CurrentUser,
    session: AsyncSession = Depends(get_session),
) -> DashboardRead:
    result = await AnalyticsRepository(session).dashboard(current_user.id)
    return DashboardRead.model_validate(result)
