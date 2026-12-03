"""Enrolment from the dashboard: reserve the wand and give the user a new slot (ADRs 0008, 0009).

No response here ever carries a recording, not even to its owner (ADR 0009, item 6).
"""

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database import get_db
from app.dependencies import get_current_session
from app.models import Enrolment, UserSession
from app.routers.gesture_capture import GestureCaptureResponse
from app.services.enrolment import retire_secret_gesture, stored_recordings
from app.services.gesture_capture import GestureCaptureManager, WandBusyError

router = APIRouter(prefix="/api/enrolment", tags=["enrolment"])


class EnrolmentStartResponse(GestureCaptureResponse):
    slot: int


class EnrolmentStatus(BaseModel):
    enrolling: bool
    recordings_stored: int


@router.post("", response_model=EnrolmentStartResponse, status_code=status.HTTP_201_CREATED)
async def start_enrolment(
    request: Request,
    session: UserSession = Depends(get_current_session),
    db: Session = Depends(get_db),
) -> EnrolmentStartResponse:
    """Reserve the wand and open an enrolment under a new slot, dropping any earlier secret gesture.

    Stop it with DELETE /api/gesture-capture/{capture_token}, like any wand reservation.
    """
    manager: GestureCaptureManager = request.app.state.gesture_capture
    try:
        capture = await manager.start_capture(
            owner_token_id=session.token_id,
            owner_user_id=session.user_id,
            ttl_seconds=request.app.state.settings.enrolment_ttl_seconds,
        )
    except WandBusyError:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="wand busy")

    try:
        retired = retire_secret_gesture(db, session.user_id)
        enrolment = Enrolment(user_id=session.user_id)
        db.add(enrolment)
        db.commit()
    except Exception:
        db.rollback()
        await manager.stop_capture(capture["capture_token"])
        raise
    await manager.set_enrolment_slot(capture["capture_token"], enrolment.slot)
    if retired:
        request.app.state.mqtt_bridge.publish_retired_slots()
    return EnrolmentStartResponse(**capture, slot=enrolment.slot)


@router.get("", response_model=EnrolmentStatus)
async def get_enrolment_status(
    request: Request,
    session: UserSession = Depends(get_current_session),
    db: Session = Depends(get_db),
) -> EnrolmentStatus:
    open_slot = await request.app.state.gesture_capture.enrolment_slot_holding_wand()
    my_slot = db.scalar(select(Enrolment.slot).where(Enrolment.user_id == session.user_id))
    return EnrolmentStatus(
        enrolling=open_slot is not None and open_slot == my_slot,
        recordings_stored=stored_recordings(db, session.user_id),
    )
