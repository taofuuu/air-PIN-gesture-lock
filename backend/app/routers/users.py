from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.database import get_db
from app.dependencies import get_current_user
from app.models import User, UserLockPin
from app.schemas.users import (
    DeleteAccountResponse,
    SetWandPinRequest,
    UpdateProfileRequest,
    UserDetail,
    WandPinStatusResponse,
)
from app.services.security import (
    hash_account_password,
    hash_gesture_password,
    verify_account_password,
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


@router.get("/me", response_model=UserDetail)
def get_my_profile(current_user: User = Depends(get_current_user)) -> UserDetail:
    return serialize_user_detail(current_user)


@router.patch("/me", response_model=UserDetail)
def update_my_profile(
    payload: UpdateProfileRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> UserDetail:
    if not verify_account_password(payload.current_password, current_user.password_hash):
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

    if payload.new_password is not None:
        current_user.password_hash = hash_account_password(payload.new_password)

    current_user.updated_at = datetime.now(timezone.utc)
    db.add(current_user)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Username is already taken",
        )
    db.refresh(current_user)
    return serialize_user_detail(current_user)


@router.delete("/me", response_model=DeleteAccountResponse)
async def delete_my_account(
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> DeleteAccountResponse:
    deleted_id = current_user.id
    db.delete(current_user)
    db.commit()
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
    payload: SetWandPinRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> WandPinStatusResponse:
    if not verify_account_password(payload.current_password, current_user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Current password is incorrect",
        )

    now = datetime.now(timezone.utc)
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
        existing.updated_at = now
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
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> WandPinStatusResponse:
    existing = db.get(UserLockPin, current_user.id)
    if existing is not None:
        db.delete(existing)
        db.commit()
    return WandPinStatusResponse(configured=False)
