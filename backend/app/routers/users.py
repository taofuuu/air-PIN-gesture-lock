from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.database import get_db
from app.dependencies import get_current_user
from app.models import User
from app.schemas.users import DeleteAccountResponse, UpdateProfileRequest, UserDetail
from app.services.security import hash_gesture_password, verify_gesture_password

router = APIRouter(prefix="/api/users", tags=["users"])


@router.get("/me", response_model=UserDetail)
def get_my_profile(current_user: User = Depends(get_current_user)) -> UserDetail:
    return UserDetail.model_validate(current_user)


@router.patch("/me", response_model=UserDetail)
def update_my_profile(
    payload: UpdateProfileRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> UserDetail:
    if not verify_gesture_password(payload.current_gesture_sequence, current_user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Current gesture password is incorrect",
        )

    if payload.new_username is not None and payload.new_username != current_user.username:
        existing = db.scalar(select(User).where(User.username == payload.new_username))
        if existing is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Username is already taken",
            )
        current_user.username = payload.new_username

    if payload.new_gesture_sequence is not None:
        current_user.password_hash = hash_gesture_password(payload.new_gesture_sequence)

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
    return UserDetail.model_validate(current_user)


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
    return DeleteAccountResponse(
        detail="Account deleted successfully",
        deleted_user_id=deleted_id,
    )
