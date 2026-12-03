"""Endpoints for the lock itself, behind its device token and nothing else (ADR 0011)."""

from fastapi import APIRouter, Depends, HTTPException, Path, Request, status
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.database import get_db
from app.dependencies import get_current_device
from app.models import Enrolment, EnrolmentRecording
from app.services.enrolment import (
    MAX_RECORDING_BYTES,
    RECORDINGS_PER_ENROLMENT,
    check_recording,
    enrolled_recordings,
    recordings_in,
    retire_secret_gesture,
)

router = APIRouter(prefix="/api/device", tags=["device"], dependencies=[Depends(get_current_device)])


class EnrolledSlot(BaseModel):
    slot: int
    recordings: list[str]  # in take order


@router.get("/enrolment-recordings", response_model=list[EnrolledSlot])
def download_enrolment_recordings(db: Session = Depends(get_db)) -> list[EnrolledSlot]:
    """Every enrolled user's recordings with their slots, for the lock's rebuild (ADR 0005)."""
    return [EnrolledSlot(slot=slot, recordings=csvs) for slot, csvs in enrolled_recordings(db).items()]


class StoredRecording(BaseModel):
    slot: int
    take: int


@router.put("/enrolment-recordings/{slot}/{take}", response_model=StoredRecording)
async def upload_enrolment_recording(
    slot: int,
    request: Request,
    take: int = Path(ge=1, le=RECORDINGS_PER_ENROLMENT),
    db: Session = Depends(get_db),
) -> StoredRecording:
    """Store one recording as received; a 200 means it is stored, so the lock may answer REC OK.

    The body is the recording as ml/collect.py writes it, header line included. Only the slot of
    the enrolment holding the wand is accepted (ADR 0011), and the same take sent again replaces
    the earlier copy, so a resend after a lost reply does no harm.
    """
    no_enrolment = HTTPException(status_code=status.HTTP_409_CONFLICT, detail="No open enrolment for this slot")
    if await request.app.state.gesture_capture.enrolment_slot_holding_wand() != slot:
        raise no_enrolment
    body = await request.body()
    if len(body) > MAX_RECORDING_BYTES:
        raise HTTPException(status_code=status.HTTP_413_CONTENT_TOO_LARGE, detail="Recording too long")
    try:
        csv_text = body.decode("ascii")
        check_recording(csv_text)
    except ValueError as exc:  # UnicodeDecodeError included
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from None

    # Locking the slot's row serialises this with retiring it and with a resend of the same take.
    enrolment = db.get(Enrolment, slot, with_for_update=True)
    if enrolment is None or enrolment.user_id is None:
        raise no_enrolment
    recording = db.get(EnrolmentRecording, (slot, take))
    if recording is None:
        db.add(EnrolmentRecording(slot=slot, take=take, csv=csv_text))
    else:
        recording.csv = csv_text
    db.flush()
    # The new gesture is complete: only now does the user's earlier one stop working (ADR 0012).
    retired = recordings_in(db, slot) == RECORDINGS_PER_ENROLMENT and retire_secret_gesture(
        db, enrolment.user_id, keep_slot=slot
    )
    db.commit()
    if retired:
        request.app.state.mqtt_bridge.publish_retired_slots()
    return StoredRecording(slot=slot, take=take)
