"""Enrolment recordings and the slots they belong to (ADRs 0005, 0008, 0009, 0012)."""

import uuid

from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session

from app.models import Enrolment, EnrolmentRecording

RECORDINGS_PER_ENROLMENT = 5

HEADER = "ax,ay,az,gx,gy,gz,btn"
# Keep in step with ml/collect.py (ADR 0009); #43 raises MAX_SAMPLES to 600 for secret gestures.
LEAD_IN = 5
MIN_SAMPLES, MAX_SAMPLES = 30, 200
MAX_RECORDING_BYTES = (1 + LEAD_IN + MAX_SAMPLES) * 45  # the longest row is 43 characters plus \r\n


def check_recording(csv_text: str) -> None:
    """Raise ValueError unless this is a recording as ml/collect.py writes it: the header, up to
    LEAD_IN lead-in rows with btn 0, then MIN_SAMPLES to MAX_SAMPLES rows with btn 1."""
    lines = csv_text.splitlines()
    if not lines or lines[0] != HEADER:
        raise ValueError(f"the first line must be {HEADER}")
    buttons = []
    for row in lines[1:]:
        try:
            values = [int(v) for v in row.split(",")]
        except ValueError:
            raise ValueError("every row is seven integers") from None
        if len(values) != 7 or not all(-32768 <= v <= 32767 for v in values) or values[6] not in (0, 1):
            raise ValueError("every row is seven int16 values with btn 0 or 1")
        buttons.append(values[6])
    lead_in = buttons.index(1) if 1 in buttons else len(buttons)
    samples = buttons[lead_in:]
    if lead_in > LEAD_IN or 0 in samples or not MIN_SAMPLES <= len(samples) <= MAX_SAMPLES:
        raise ValueError(
            f"up to {LEAD_IN} lead-in rows with btn 0, then {MIN_SAMPLES} to {MAX_SAMPLES} rows with btn 1"
        )


def enrolled_recordings(db: Session) -> dict[int, list[str]]:
    """Every live slot with all its recordings stored, mapped to its recordings in take order."""
    complete = (
        select(EnrolmentRecording.slot)
        .join(Enrolment, Enrolment.slot == EnrolmentRecording.slot)
        .where(Enrolment.user_id.is_not(None))
        .group_by(EnrolmentRecording.slot)
        .having(func.count() == RECORDINGS_PER_ENROLMENT)
    )
    rows = db.execute(
        select(EnrolmentRecording.slot, EnrolmentRecording.csv)
        .where(EnrolmentRecording.slot.in_(complete))
        .order_by(EnrolmentRecording.slot, EnrolmentRecording.take)
    )
    result: dict[int, list[str]] = {}
    for slot, csv_text in rows:
        result.setdefault(slot, []).append(csv_text)
    return result


def retire_secret_gesture(db: Session, user_id: uuid.UUID) -> bool:
    """Retire the user's slots and delete their recordings (ADR 0012). Does not commit."""
    slots = list(db.scalars(select(Enrolment.slot).where(Enrolment.user_id == user_id)))
    if not slots:
        return False
    # Slots first: this waits for an upload holding a slot's row, so its recording is then deleted too.
    db.execute(update(Enrolment).where(Enrolment.slot.in_(slots)).values(user_id=None))
    db.execute(delete(EnrolmentRecording).where(EnrolmentRecording.slot.in_(slots)))
    return True


def retired_slots(db: Session) -> list[int]:
    return list(db.scalars(select(Enrolment.slot).where(Enrolment.user_id.is_(None)).order_by(Enrolment.slot)))


def stored_recordings(db: Session, user_id: uuid.UUID) -> int:
    return db.scalar(
        select(func.count())
        .select_from(EnrolmentRecording)
        .join(Enrolment, Enrolment.slot == EnrolmentRecording.slot)
        .where(Enrolment.user_id == user_id)
    )
