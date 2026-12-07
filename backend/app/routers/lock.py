from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.database import get_db
from app.dependencies import get_current_user
from app.models import UnlockLog, User
from app.schemas.lock import LockStatusResponse, RemoteUnlockResponse, UnlockLogPublic
from app.services.lock_state import LockStateTracker
from app.services.mqtt_bridge import MqttBridgeService
from app.services.ws_hub import WebSocketHub

router = APIRouter(prefix="/api/lock", tags=["lock"])


def serialize_unlock_log(log: UnlockLog, username: str | None = None) -> UnlockLogPublic:
    resolved_username = username
    if resolved_username is None and log.user is not None:
        resolved_username = log.user.username
    return UnlockLogPublic(
        id=log.id,
        user_id=log.user_id,
        username=resolved_username,
        event_type=log.event_type,
        source=log.source,
        success=log.success,
        created_at=log.created_at,
    )


@router.get("/status", response_model=LockStatusResponse)
def get_lock_status(
    request: Request,
    _current_user: User = Depends(get_current_user),
) -> LockStatusResponse:
    tracker: LockStateTracker = request.app.state.lock_state
    return LockStatusResponse(**tracker.snapshot())


@router.post("/unlock", response_model=RemoteUnlockResponse)
async def remote_unlock(
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> RemoteUnlockResponse:
    mqtt_bridge: MqttBridgeService = request.app.state.mqtt_bridge
    tracker: LockStateTracker = request.app.state.lock_state
    ws_hub: WebSocketHub = request.app.state.ws_hub

    # The lock ignores an OPEN while its pulse or cooldown runs; "unlocked" spans both (config.py).
    # No await between this check and mark_unlocked() below, so two quick requests cannot both pass.
    if tracker.snapshot()["door_state"] == "unlocked":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="The lock is already open or cooling down; try again once it has relocked",
        )

    published = mqtt_bridge.publish_command("OPEN")

    log_entry = UnlockLog(
        user_id=current_user.id,
        event_type="REMOTE_OPEN",
        source="WEB",
        success=published,
    )
    db.add(log_entry)
    db.commit()
    db.refresh(log_entry)

    serialized_log = serialize_unlock_log(log_entry, username=current_user.username)

    if not published:
        await ws_hub.broadcast(
            {
                "type": "unlock_event",
                **serialized_log.model_dump(mode="json"),
            }
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="MQTT broker is unreachable; remote unlock command was not sent",
        )

    state = tracker.mark_unlocked()

    await ws_hub.broadcast(
        {
            "type": "device_status",
            "device_online": state["device_online"],
            "door_state": state["door_state"],
            "last_updated": state["last_updated"].isoformat(),
        }
    )
    await ws_hub.broadcast(
        {
            "type": "unlock_event",
            **serialized_log.model_dump(mode="json"),
        }
    )

    return RemoteUnlockResponse(
        detail="Remote unlock command sent",
        command_published=True,
        device_online=state["device_online"],
        door_state=state["door_state"],
        log=serialized_log,
    )


@router.get("/logs", response_model=list[UnlockLogPublic])
def list_unlock_logs(
    limit: int = Query(default=50, ge=1, le=200),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[UnlockLogPublic]:
    stmt = (
        select(UnlockLog)
        .options(joinedload(UnlockLog.user))
        .order_by(UnlockLog.created_at.desc(), UnlockLog.id.desc())
        .limit(limit)
    )
    if current_user.role != "admin":
        stmt = stmt.where(UnlockLog.user_id == current_user.id)

    rows = db.scalars(stmt).all()
    return [serialize_unlock_log(row) for row in rows]
