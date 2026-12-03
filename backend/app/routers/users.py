from datetime import datetime, timezone
import uuid

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.database import get_db
from app.dependencies import get_current_session, get_current_user
from app.models import User, UserLockPin, UserSession
from app.schemas.users import (
    DeleteAccountResponse,
    DeleteWandPinRequest,
    SetWandPinRequest,
    UpdateProfileRequest,
    UserDetail,
    WandPinStatusResponse,
)
from app.services.enrolment import retire_secret_gesture
from app.services.security import (
    hash_account_password,
    hash_gesture_password,
)

router = APIRouter(prefix="/api/users", tags=["users"])


def serialize_user_detail(user: User) -> UserDetail:
    lock_pin = user.lock_pin
    return UserDetail(
        id=user.id,
        username=user.username,
        role=user.role,
        created_at=user.created_at,
        updated_at=user.updated_at,
        has_wand_pin=lock_pin is not None,
        wand_pin_length=lock_pin.gesture_count if lock_pin is not None else None,
    )


def ensure_other_admin_remains(db: Session, target: User) -> None:
    """Refuse a change that would leave the install with no admin."""
    if target.role != "admin":
        return
    other_admin = db.scalar(
        select(User.id).where(User.role == "admin", User.id != target.id).limit(1)
    )
    if other_admin is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Cannot remove the last admin",
        )


@router.get("/me", response_model=UserDetail)
def get_my_profile(current_user: User = Depends(get_current_user)) -> UserDetail:
    return serialize_user_detail(current_user)


@router.patch("/me", response_model=UserDetail)
async def update_my_profile(
    request: Request,
    payload: UpdateProfileRequest,
    session: UserSession = Depends(get_current_session),
    db: Session = Depends(get_db),
) -> UserDetail:
    current_user = session.user
    if not request.app.state.login_guard.verify(
        current_user.username, payload.current_password, current_user.password_hash
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Current password is incorrect",
        )

    if payload.new_username is not None and payload.new_username != current_user.username:
        existing = db.scalar(select(User).where(User.username == payload.new_username))
        if existing is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Username is already taken",
            )
        current_user.username = payload.new_username

    revoked_token_ids: list[uuid.UUID] = []
    now = datetime.now(timezone.utc)
    if payload.new_password is not None:
        current_user.password_hash = hash_account_password(payload.new_password)
        revoked_token_ids = list(
            db.scalars(
                select(UserSession.token_id).where(
                    UserSession.user_id == current_user.id,
                    UserSession.token_id != session.token_id,
                    UserSession.revoked_at.is_(None),
                )
            )
        )
        if revoked_token_ids:
            db.execute(
                update(UserSession)
                .where(UserSession.token_id.in_(revoked_token_ids))
                .values(revoked_at=now)
            )

    current_user.updated_at = now
    db.add(current_user)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Username is already taken",
        )

    for revoked_tid in revoked_token_ids:
        await request.app.state.ws_hub.close_for_token(revoked_tid, code=1008)
        await request.app.state.gesture_capture.stop_for_token(revoked_tid)

    db.refresh(current_user)
    return serialize_user_detail(current_user)


@router.delete("/me", response_model=DeleteAccountResponse)
async def delete_my_account(
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> DeleteAccountResponse:
    ensure_other_admin_remains(db, current_user)
    deleted_id = current_user.id
    retired = retire_secret_gesture(db, current_user.id)
    db.delete(current_user)
    db.commit()
    if retired:
        request.app.state.mqtt_bridge.publish_retired_slots()
    await request.app.state.ws_hub.close_for_user(deleted_id, code=1008)
    await request.app.state.gesture_capture.stop_for_user(deleted_id)
    return DeleteAccountResponse(
        detail="Account deleted successfully",
        deleted_user_id=deleted_id,
    )


@router.get("/me/wand-pin", response_model=WandPinStatusResponse)
def get_my_wand_pin(current_user: User = Depends(get_current_user)) -> WandPinStatusResponse:
    lock_pin = current_user.lock_pin
    if lock_pin is None:
        return WandPinStatusResponse(configured=False)
    return WandPinStatusResponse(
        configured=True,
        gesture_count=lock_pin.gesture_count,
        updated_at=lock_pin.updated_at,
    )


@router.put("/me/wand-pin", response_model=WandPinStatusResponse)
def set_my_wand_pin(
    request: Request,
    payload: SetWandPinRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> WandPinStatusResponse:
    if not request.app.state.login_guard.verify(
        current_user.username, payload.current_password, current_user.password_hash
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Current password is incorrect",
        )

    pin_hash = hash_gesture_password(payload.gesture_sequence)
    gesture_count = len(payload.gesture_sequence)

    existing = db.get(UserLockPin, current_user.id)
    if existing is None:
        lock_pin = UserLockPin(
            user_id=current_user.id,
            pin_hash=pin_hash,
            gesture_count=gesture_count,
        )
        db.add(lock_pin)
    else:
        existing.pin_hash = pin_hash
        existing.gesture_count = gesture_count
        lock_pin = existing

    db.commit()
    db.refresh(lock_pin)
    return WandPinStatusResponse(
        configured=True,
        gesture_count=lock_pin.gesture_count,
        updated_at=lock_pin.updated_at,
    )


@router.delete("/me/wand-pin", response_model=WandPinStatusResponse)
def delete_my_wand_pin(
    request: Request,
    payload: DeleteWandPinRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> WandPinStatusResponse:
    if not request.app.state.login_guard.verify(
        current_user.username, payload.current_password, current_user.password_hash
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Current password is incorrect",
        )

    existing = db.get(UserLockPin, current_user.id)
    if existing is not None:
        db.delete(existing)
        db.commit()
    return WandPinStatusResponse(configured=False)
