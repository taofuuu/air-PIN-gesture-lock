import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database import get_db
from app.dependencies import require_admin
from app.models import User
from app.schemas.users import DeleteAccountResponse, UserDetail

router = APIRouter(prefix="/api/admin", tags=["admin"])


@router.get("/users", response_model=list[UserDetail])
def list_all_users(
    _admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> list[UserDetail]:
    users = db.scalars(select(User).order_by(User.created_at.desc(), User.username.asc())).all()
    return [UserDetail.model_validate(u) for u in users]


@router.delete("/users/{user_id}", response_model=DeleteAccountResponse)
def delete_user_by_admin(
    user_id: uuid.UUID,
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
    return DeleteAccountResponse(
        detail="User deleted successfully",
        deleted_user_id=user_id,
    )
