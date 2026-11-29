import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import CurrentUser, get_http_checker
from app.core.exceptions import MonitorNotFoundError, UnsafeUrlError
from app.db.session import get_session
from app.schemas.monitor import MonitorCreate, MonitorRead, MonitorUpdate
from app.schemas.monitor_check import MonitorCheckRead
from app.services.http_checker import HttpChecker
from app.services.monitor import MonitorService
from app.services.monitor_check import MonitorCheckService

router = APIRouter(prefix="/monitors", tags=["monitors"])

_NOT_FOUND = {404: {"description": "Monitor not found"}}
_UNAUTHORIZED = {401: {"description": "Missing, expired or invalid token"}}


def _not_found() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_404_NOT_FOUND,
        detail="Monitor not found",
    )


def _invalid_url(exc: UnsafeUrlError) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
        detail=[{"type": "value_error", "loc": ["body", "url"], "msg": str(exc)}],
    )


@router.post(
    "",
    response_model=MonitorRead,
    status_code=status.HTTP_201_CREATED,
    responses={**_UNAUTHORIZED},
)
async def create_monitor(
    payload: MonitorCreate,
    current_user: CurrentUser,
    session: AsyncSession = Depends(get_session),
) -> MonitorRead:
    try:
        monitor = await MonitorService(session).create(
            current_user, payload.model_dump()
        )
    except UnsafeUrlError as exc:
        raise _invalid_url(exc) from None
    return MonitorRead.model_validate(monitor)


@router.get(
    "",
    response_model=list[MonitorRead],
    responses={**_UNAUTHORIZED},
)
async def list_monitors(
    current_user: CurrentUser,
    session: AsyncSession = Depends(get_session),
) -> list[MonitorRead]:
    monitors = await MonitorService(session).list_for_user(current_user)
    return [MonitorRead.model_validate(monitor) for monitor in monitors]


@router.get(
    "/{monitor_id}",
    response_model=MonitorRead,
    responses={**_UNAUTHORIZED, **_NOT_FOUND},
)
async def get_monitor(
    monitor_id: uuid.UUID,
    current_user: CurrentUser,
    session: AsyncSession = Depends(get_session),
) -> MonitorRead:
    try:
        monitor = await MonitorService(session).get(current_user, monitor_id)
    except MonitorNotFoundError:
        raise _not_found() from None
    return MonitorRead.model_validate(monitor)


@router.patch(
    "/{monitor_id}",
    response_model=MonitorRead,
    responses={**_UNAUTHORIZED, **_NOT_FOUND},
)
async def update_monitor(
    monitor_id: uuid.UUID,
    payload: MonitorUpdate,
    current_user: CurrentUser,
    session: AsyncSession = Depends(get_session),
) -> MonitorRead:
    try:
        monitor = await MonitorService(session).update(
            current_user, monitor_id, payload.model_dump(exclude_unset=True)
        )
    except MonitorNotFoundError:
        raise _not_found() from None
    except UnsafeUrlError as exc:
        raise _invalid_url(exc) from None
    return MonitorRead.model_validate(monitor)


@router.delete(
    "/{monitor_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses={**_UNAUTHORIZED, **_NOT_FOUND},
)
async def delete_monitor(
    monitor_id: uuid.UUID,
    current_user: CurrentUser,
    session: AsyncSession = Depends(get_session),
) -> None:
    try:
        await MonitorService(session).delete(current_user, monitor_id)
    except MonitorNotFoundError:
        raise _not_found() from None


@router.post(
    "/{monitor_id}/check",
    response_model=MonitorCheckRead,
    status_code=status.HTTP_201_CREATED,
    responses={**_UNAUTHORIZED, **_NOT_FOUND},
)
async def check_monitor(
    monitor_id: uuid.UUID,
    current_user: CurrentUser,
    checker: HttpChecker = Depends(get_http_checker),
    session: AsyncSession = Depends(get_session),
) -> MonitorCheckRead:
    try:
        check = await MonitorCheckService(session, checker).check_now(
            current_user, monitor_id
        )
    except MonitorNotFoundError:
        raise _not_found() from None
    return MonitorCheckRead.model_validate(check)
