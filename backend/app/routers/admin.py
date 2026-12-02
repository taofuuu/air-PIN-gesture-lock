import uuid

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.database import get_db
from app.dependencies import require_admin
from app.models import User
from app.routers.users import serialize_user_detail
from app.schemas.users import DeleteAccountResponse, UserDetail

router = APIRouter(prefix="/api/admin", tags=["admin"])


@router.get("/users", response_model=list[UserDetail])
def list_all_users(
    _admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> list[UserDetail]:
    users = db.scalars(
        select(User)
        .options(joinedload(User.lock_pin))
        .order_by(User.created_at.desc(), User.username.asc())
    ).all()
    return [serialize_user_detail(u) for u in users]


@router.delete("/users/{user_id}", response_model=DeleteAccountResponse)
async def delete_user_by_admin(
    user_id: uuid.UUID,
    request: Request,
    _admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> DeleteAccountResponse:
    target = db.get(User, user_id)
    if target is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found",
        )
    db.delete(target)
    db.commit()
    await request.app.state.ws_hub.close_for_user(user_id, code=1008)
    await request.app.state.gesture_capture.stop_for_user(user_id)
    return DeleteAccountResponse(
        detail="User deleted successfully",
        deleted_user_id=user_id,
    )
