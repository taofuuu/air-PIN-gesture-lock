import uuid

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database import get_db
from app.dependencies import require_admin
from app.models import User
from app.routers.users import ensure_other_admin_remains, serialize_user_detail
from app.schemas.users import AdminUserDetail, DeleteAccountResponse, UpdateUserRoleRequest, UserDetail
from app.services.enrolment import enrolment_summaries_by_user, retire_secret_gesture

router = APIRouter(prefix="/api/admin", tags=["admin"])


@router.get("/users", response_model=list[AdminUserDetail])
def list_all_users(
    _admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> list[AdminUserDetail]:
    users = db.scalars(
        select(User)
        .order_by(User.created_at.desc(), User.username.asc())
    ).all()
    summaries = enrolment_summaries_by_user(db, [u.id for u in users])
    return [
        AdminUserDetail(
            id=u.id,
            username=u.username,
            role=u.role,
            created_at=u.created_at,
            updated_at=u.updated_at,
            enrolled=summaries[u.id]["enrolled"],
            lock_rebuilt=summaries[u.id]["lock_rebuilt"],
        )
        for u in users
    ]


@router.patch("/users/{user_id}", response_model=UserDetail)
async def update_user_role(
    user_id: uuid.UUID,
    payload: UpdateUserRoleRequest,
    request: Request,
    _admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> UserDetail:
    target = db.get(User, user_id)
    if target is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found",
        )
    if payload.role == target.role:
        return serialize_user_detail(target)

    if payload.role != "admin":
        ensure_other_admin_remains(db, target)
    target.role = payload.role
    db.add(target)
    db.commit()
    db.refresh(target)
    # An open events socket keeps the role it connected with, so end them and let the client
    # reconnect under the new one. Not 1008: the dashboard reads that code as a session that is
    # gone and stops reconnecting.
    await request.app.state.ws_hub.close_for_user(user_id, code=1001)
    return serialize_user_detail(target)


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
    ensure_other_admin_remains(db, target)
    retired = retire_secret_gesture(db, target.id)
    db.delete(target)
    db.commit()
    if retired:
        request.app.state.mqtt_bridge.publish_retired_slots()
    await request.app.state.ws_hub.close_for_user(user_id, code=1008)
    await request.app.state.gesture_capture.stop_for_user(user_id)
    return DeleteAccountResponse(
        detail="User deleted successfully",
        deleted_user_id=user_id,
    )
