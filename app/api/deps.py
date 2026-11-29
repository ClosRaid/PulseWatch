from typing import Annotated

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import InvalidTokenError, TokenExpiredError
from app.db.session import get_session
from app.models.user import User
from app.services.auth import AuthService
from app.services.http_checker import HttpChecker

bearer_scheme = HTTPBearer(auto_error=False)


def _unauthorized(detail: str) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail=detail,
        headers={"WWW-Authenticate": "Bearer"},
    )


async def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    session: AsyncSession = Depends(get_session),
) -> User:
    if credentials is None:
        raise _unauthorized("Not authenticated")
    try:
        return await AuthService(session).get_user_by_token(credentials.credentials)
    except TokenExpiredError:
        raise _unauthorized("Token has expired") from None
    except InvalidTokenError:
        raise _unauthorized("Invalid token") from None


CurrentUser = Annotated[User, Depends(get_current_user)]


def get_http_checker(request: Request) -> HttpChecker:
    return HttpChecker(request.app.state.http_client)
