"""Enrolment from the dashboard: reserve the wand and give the user a new slot (ADRs 0008, 0009).

No response here ever carries a recording, not even to its owner (ADR 0009, item 6).
"""

from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.database import get_db
from app.dependencies import get_current_session
from app.models import Enrolment, UserSession
from app.routers.gesture_capture import GestureCaptureResponse, StopCaptureResponse
from app.services.enrolment import (
    RECORDINGS_PER_ENROLMENT,
    is_enrolled,
    recordings_in,
    takes_metadata_in,
    user_enrolment_summary,
)
from app.services.gesture_capture import GestureCaptureManager, WandBusyError

router = APIRouter(prefix="/api/enrolment", tags=["enrolment"])


class EnrolmentStartResponse(GestureCaptureResponse):
    slot: int


class EnrolmentStatus(BaseModel):
    enrolling: bool  # this user's enrolment holds the wand
    recordings_stored: int  # in that enrolment
    enrolled: bool  # the lock opens for this user


class EnrolmentTakeStatus(BaseModel):
    take: int
    status: Literal["pending", "accepted", "refused"]
    duration_seconds: float | None = None
    reason: str | None = None
    updated_at: datetime | None = None


class EnrolmentPrerequisites(BaseModel):
    mqtt_enabled: bool
    mqtt_connected: bool
    device_online: bool
    device_auth_configured: bool


class EnrolmentDetailsResponse(BaseModel):
    enrolled: bool
    enrolled_at: datetime | None = None
    lock_rebuilt: bool
    lock_rebuilt_at: datetime | None = None
    enrolling: bool
    wand_busy_by_other: bool
    enrolment_slot: int | None = None
    expires_at: datetime | None = None
    takes_required: int = RECORDINGS_PER_ENROLMENT
    recordings_stored: int
    takes: list[EnrolmentTakeStatus]
    # What the lock says of each hold before the takes are uploaded (interface 4, TRY lines); empty unless enrolling
    tries: list[Literal["pending", "recorded", "again", "unlike"]] = []
    try_result: Literal["taken", "again", "redo", "common", "agreed", "failed"] | None = None
    prerequisites: EnrolmentPrerequisites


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
    # The lock records the takes, so an enrolment it never hears about must not hold the wand.
    if not request.app.state.mqtt_bridge.publish_command(f"ENROL {enrolment.slot}"):
        await manager.stop_capture(capture["capture_token"])
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="lock unreachable")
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


@router.get("/details", response_model=EnrolmentDetailsResponse)
async def get_enrolment_details(
    request: Request,
    session: UserSession = Depends(get_current_session),
    db: Session = Depends(get_db),
) -> EnrolmentDetailsResponse:
    """Dashboard enrolment state: readiness, wand busy state, per-take pass/fail/duration, and rebuild status."""
    summary = user_enrolment_summary(db, session.user_id)
    active = await request.app.state.gesture_capture.active_snapshot()

    enrolling = False
    enrolment_slot: int | None = None
    expires_at: datetime | None = None
    stored_takes: dict[int, dict] = {}
    feedback_by_take: dict[int, dict] = {}
    tries: list[str] = []
    try_result: str | None = None

    if active is not None and active["owner_user_id"] == session.user_id and active["enrolment_slot"] is not None:
        open_enrolment = db.get(Enrolment, active["enrolment_slot"])
        if open_enrolment is not None and open_enrolment.user_id == session.user_id:
            enrolling = True
            enrolment_slot = active["enrolment_slot"]
            expires_at = active["expires_at"]
            stored_takes = takes_metadata_in(db, enrolment_slot)
            feedback_by_take = active["take_feedback"]
            tries = active["tries"]
            try_result = active["try_result"]

    wand_busy_by_other = active is not None and not enrolling

    takes: list[EnrolmentTakeStatus] = []
    for take_num in range(1, RECORDINGS_PER_ENROLMENT + 1):
        fb = feedback_by_take.get(take_num)
        stored = stored_takes.get(take_num)
        if fb is not None and fb["status"] == "refused":
            takes.append(
                EnrolmentTakeStatus(
                    take=take_num,
                    status="refused",
                    duration_seconds=None,
                    reason=fb.get("reason"),
                    updated_at=fb.get("timestamp"),
                )
            )
        elif stored is not None:
            takes.append(
                EnrolmentTakeStatus(
                    take=take_num,
                    status="accepted",
                    duration_seconds=stored["duration_seconds"],
                    reason=None,
                    updated_at=stored["updated_at"],
                )
            )
        else:
            takes.append(EnrolmentTakeStatus(take=take_num, status="pending"))

    lock_snapshot = request.app.state.lock_state.snapshot()
    settings = request.app.state.settings
    prerequisites = EnrolmentPrerequisites(
        mqtt_enabled=bool(settings.mqtt_enabled),
        mqtt_connected=bool(request.app.state.mqtt_bridge.is_connected),
        device_online=bool(lock_snapshot["device_online"]),
        device_auth_configured=bool(settings.device_token_sha256.strip()),
    )

    return EnrolmentDetailsResponse(
        enrolled=summary["enrolled"],
        enrolled_at=summary["enrolled_at"],
        lock_rebuilt=summary["lock_rebuilt"],
        lock_rebuilt_at=summary["lock_rebuilt_at"],
        enrolling=enrolling,
        wand_busy_by_other=wand_busy_by_other,
        enrolment_slot=enrolment_slot,
        expires_at=expires_at,
        takes_required=RECORDINGS_PER_ENROLMENT,
        recordings_stored=len(stored_takes),
        takes=takes,
        tries=tries,
        try_result=try_result,
        prerequisites=prerequisites,
    )


@router.delete("", response_model=StopCaptureResponse)
async def cancel_my_enrolment(
    request: Request,
    session: UserSession = Depends(get_current_session),
) -> StopCaptureResponse:
    """Release the wand reservation if it belongs to the signed-in user."""
    await request.app.state.gesture_capture.stop_for_user(session.user_id)
    return StopCaptureResponse(detail="Enrolment cancelled")
