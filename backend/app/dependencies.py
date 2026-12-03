from datetime import datetime, timezone
import hashlib
import hmac
import uuid

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import User, UserSession

bearer_scheme = HTTPBearer(auto_error=False)


def _as_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def validate_session_token(raw_token: str | None, db: Session) -> UserSession | None:
    """Validate a raw session token_id against PostgreSQL (exists, not revoked, not expired)."""
    if not raw_token:
        return None
    try:
        token_uuid = uuid.UUID(raw_token.strip())
    except ValueError:
        return None

    session = db.get(UserSession, token_uuid)
    if session is None or session.revoked_at is not None:
        return None

    now = datetime.now(timezone.utc)
    if _as_utc(session.expires_at) <= now:
        return None

    if session.user is None:
        return None

    return session


def get_current_session(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    db: Session = Depends(get_db),
) -> UserSession:
    auth_error = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Invalid, expired, or revoked session token",
        headers={"WWW-Authenticate": "Bearer"},
    )

    if credentials is None or credentials.scheme.lower() != "bearer":
        raise auth_error

    session = validate_session_token(credentials.credentials, db)
    if session is None:
        raise auth_error

    return session


def get_current_user(session: UserSession = Depends(get_current_session)) -> User:
    return session.user


def require_admin(current_user: User = Depends(get_current_user)) -> User:
    if current_user.role != "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Admin privileges required",
        )
    return current_user


def get_current_device(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
) -> None:
    """Accept only the lock's device token (ADR 0011). No user session passes, and nothing else does."""
    expected = request.app.state.settings.device_token_sha256.strip().lower()
    if credentials is not None and credentials.scheme.lower() == "bearer" and expected:
        presented = hashlib.sha256(credentials.credentials.encode()).hexdigest()
        if hmac.compare_digest(presented, expected):
            return
    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Invalid device token",
        headers={"WWW-Authenticate": "Bearer"},
    )
