"""Enrolment from the dashboard: reserve the wand and give the user a new slot (ADRs 0008, 0009).

No response here ever carries a recording, not even to its owner (ADR 0009, item 6).
"""

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.database import get_db
from app.dependencies import get_current_session
from app.models import Enrolment, UserSession
from app.routers.gesture_capture import GestureCaptureResponse
from app.services.enrolment import is_enrolled, recordings_in
from app.services.gesture_capture import GestureCaptureManager, WandBusyError

router = APIRouter(prefix="/api/enrolment", tags=["enrolment"])


class EnrolmentStartResponse(GestureCaptureResponse):
    slot: int


class EnrolmentStatus(BaseModel):
    enrolling: bool  # this user's enrolment holds the wand
    recordings_stored: int  # in that enrolment
    enrolled: bool  # the lock opens for this user


@router.post("", response_model=EnrolmentStartResponse, status_code=status.HTTP_201_CREATED)
async def start_enrolment(
    request: Request,
    session: UserSession = Depends(get_current_session),
    db: Session = Depends(get_db),
) -> EnrolmentStartResponse:
    """Reserve the wand and open an enrolment under a new slot.

    Any earlier secret gesture keeps working until this enrolment has all its recordings.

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
        enrolment = Enrolment(user_id=session.user_id)
        db.add(enrolment)
        db.commit()
    except Exception:
        db.rollback()
        await manager.stop_capture(capture["capture_token"])
        raise
    await manager.set_enrolment_slot(capture["capture_token"], enrolment.slot)
    return EnrolmentStartResponse(**capture, slot=enrolment.slot)


@router.get("", response_model=EnrolmentStatus)
async def get_enrolment_status(
    request: Request,
    session: UserSession = Depends(get_current_session),
    db: Session = Depends(get_db),
) -> EnrolmentStatus:
    open_slot = await request.app.state.gesture_capture.enrolment_slot_holding_wand()
    open_enrolment = db.get(Enrolment, open_slot) if open_slot is not None else None
    enrolling = open_enrolment is not None and open_enrolment.user_id == session.user_id
    return EnrolmentStatus(
        enrolling=enrolling,
        recordings_stored=recordings_in(db, open_slot) if enrolling else 0,
        enrolled=is_enrolled(db, session.user_id),
    )
