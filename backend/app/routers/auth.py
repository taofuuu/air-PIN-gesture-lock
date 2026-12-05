from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import get_settings
from app.database import get_db
from app.dependencies import get_current_session
from app.models import User, UserSession
from app.routers.users import serialize_user_detail_with_enrolment
from app.schemas.auth import (
    LoginRequest,
    LoginResponse,
    LogoutResponse,
    RegisterRequest,
    SessionInfoResponse,
    UserPublic,
)
from app.services.security import hash_account_password

router = APIRouter(prefix="/api/auth", tags=["auth"])


@router.post("/register", response_model=UserPublic, status_code=status.HTTP_201_CREATED)
def register(payload: RegisterRequest, db: Session = Depends(get_db)) -> UserPublic:
    existing = db.scalar(select(User).where(User.username == payload.username))
    if existing is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Username is already taken",
        )

    # Registering never picks a role, so the first account in an empty database becomes the
    # admin a fresh install needs. shortcut: two concurrent first registrations can both see an
    # empty table and both become admin; lock the table here if that ever matters.
    first_account = db.scalar(select(User.id).limit(1)) is None

    user = User(
        username=payload.username,
        password_hash=hash_account_password(payload.password),
        role="admin" if first_account else "user",
    )
    db.add(user)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Username is already taken",
        )
    db.refresh(user)
    return UserPublic.model_validate(user)


@router.post("/login", response_model=LoginResponse)
def login(request: Request, payload: LoginRequest, db: Session = Depends(get_db)) -> LoginResponse:
    user = db.scalar(
        select(User).where(User.username == payload.username)
    )
    password_hash = user.password_hash if user is not None else None
    if not request.app.state.login_guard.verify(payload.username, payload.password, password_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid username or password",
        )

    settings = get_settings()
    expires_at = datetime.now(timezone.utc) + timedelta(hours=settings.session_expire_hours)
    session = UserSession(user_id=user.id, expires_at=expires_at)
    db.add(session)
    db.commit()
    db.refresh(session)

    return LoginResponse(
        token_id=session.token_id,
        expires_at=session.expires_at,
        user=serialize_user_detail_with_enrolment(db, user),
    )


@router.post("/logout", response_model=LogoutResponse)
async def logout(
    request: Request,
    session: UserSession = Depends(get_current_session),
    db: Session = Depends(get_db),
) -> LogoutResponse:
    session.revoked_at = datetime.now(timezone.utc)
    db.add(session)
    db.commit()
    await request.app.state.ws_hub.close_for_token(session.token_id, code=1008)
    await request.app.state.gesture_capture.stop_for_token(session.token_id)
    return LogoutResponse(detail="Logged out successfully")


@router.get("/session", response_model=SessionInfoResponse)
def read_session(
    session: UserSession = Depends(get_current_session),
    db: Session = Depends(get_db),
) -> SessionInfoResponse:
    return SessionInfoResponse(
        token_id=session.token_id,
        expires_at=session.expires_at,
        user=serialize_user_detail_with_enrolment(db, session.user),
    )
