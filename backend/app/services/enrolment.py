"""Enrolment recordings and the slots they belong to (ADRs 0005, 0008, 0009, 0012)."""

from datetime import datetime, timezone
from typing import Any
import uuid

from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session

from app.models import Enrolment, EnrolmentRecording, EnrolmentSyncState, User

RECORDINGS_PER_ENROLMENT = 5
SAMPLE_RATE_HZ = 100.0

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


def _complete_slots():
    """Live slots with all their recordings stored: the users the lock opens for."""
    return (
        select(EnrolmentRecording.slot)
        .join(Enrolment, Enrolment.slot == EnrolmentRecording.slot)
        .where(Enrolment.user_id.is_not(None))
        .group_by(EnrolmentRecording.slot)
        .having(func.count() == RECORDINGS_PER_ENROLMENT)
    )


def enrolled_recordings(db: Session) -> dict[int, list[str]]:
    """Every complete live slot, mapped to its recordings in take order."""
    complete = _complete_slots()
    rows = db.execute(
        select(EnrolmentRecording.slot, EnrolmentRecording.csv)
        .where(EnrolmentRecording.slot.in_(complete))
        .order_by(EnrolmentRecording.slot, EnrolmentRecording.take)
    )
    result: dict[int, list[str]] = {}
    for slot, csv_text in rows:
        result.setdefault(slot, []).append(csv_text)
    return result


def retire_secret_gesture(db: Session, user_id: uuid.UUID, keep_slot: int | None = None) -> bool:
    """Retire the user's slots but keep_slot and delete their recordings (ADR 0012). Does not commit."""
    slots = list(
        db.scalars(select(Enrolment.slot).where(Enrolment.user_id == user_id, Enrolment.slot != keep_slot))
    )
    if not slots:
        return False
    # Slots first: this waits for an upload holding a slot's row, so its recording is then deleted too.
    db.execute(update(Enrolment).where(Enrolment.slot.in_(slots)).values(user_id=None))
    db.execute(delete(EnrolmentRecording).where(EnrolmentRecording.slot.in_(slots)))
    return True


def retired_slots(db: Session) -> list[int]:
    return list(db.scalars(select(Enrolment.slot).where(Enrolment.user_id.is_(None)).order_by(Enrolment.slot)))


def recordings_in(db: Session, slot: int) -> int:
    return db.scalar(select(func.count()).select_from(EnrolmentRecording).where(EnrolmentRecording.slot == slot))


def is_enrolled(db: Session, user_id: uuid.UUID) -> bool:
    return db.scalar(
        select(Enrolment.slot).where(Enrolment.user_id == user_id, Enrolment.slot.in_(_complete_slots())).limit(1)
    ) is not None


def user_for_slot(db: Session, slot: int) -> User | None:
    """The user a slot credits; a retired or unknown slot credits nobody (ADR 0008)."""
    enrolment = db.get(Enrolment, slot)
    return db.get(User, enrolment.user_id) if enrolment is not None and enrolment.user_id is not None else None


def _as_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def recording_duration_seconds(csv_text: str) -> float:
    """Gesture duration in seconds from btn=1 rows at 100 Hz; never exposes sample values (ADR 0009)."""
    gesture_rows = 0
    for line in csv_text.splitlines()[1:]:
        if line.endswith(",1"):
            gesture_rows += 1
    return round(gesture_rows / SAMPLE_RATE_HZ, 2)


def takes_metadata_in(db: Session, slot: int) -> dict[int, dict[str, Any]]:
    """Safe per-take metadata (take number, duration, timestamp) for an enrolment slot; never samples."""
    rows = db.execute(
        select(EnrolmentRecording.take, EnrolmentRecording.csv, EnrolmentRecording.updated_at)
        .where(EnrolmentRecording.slot == slot)
        .order_by(EnrolmentRecording.take)
    ).all()
    result: dict[int, dict[str, Any]] = {}
    for take, csv_text, updated_at in rows:
        result[take] = {
            "duration_seconds": recording_duration_seconds(csv_text),
            "updated_at": _as_utc(updated_at),
        }
    return result


def mark_slots_synced(
    db: Session,
    slots: list[int],
    synced_at: datetime | None = None,
) -> datetime:
    """Record that the lock fetched or matched these enrolled slots. Does not commit."""
    now = _as_utc(synced_at) or datetime.now(timezone.utc)
    for slot in slots:
        existing = db.get(EnrolmentSyncState, slot)
        if existing is None:
            db.add(EnrolmentSyncState(slot=slot, synced_at=now))
        else:
            existing.synced_at = now
    return now


def mark_slot_synced_if_complete(
    db: Session,
    slot: int,
    synced_at: datetime | None = None,
) -> datetime | None:
    """Mark a live, complete slot as synced when the lock proves it holds it (e.g. MATCH <slot>)."""
    complete = db.scalar(select(Enrolment.slot).where(Enrolment.slot == slot, Enrolment.slot.in_(_complete_slots())))
    if complete is None:
        return None
    existing = db.get(EnrolmentSyncState, slot)
    latest_upload = _as_utc(
        db.scalar(select(func.max(EnrolmentRecording.updated_at)).where(EnrolmentRecording.slot == slot))
    )
    if existing is not None and (latest_upload is None or _as_utc(existing.synced_at) >= latest_upload):
        return None
    return mark_slots_synced(db, [slot], synced_at=synced_at)


def clear_slot_sync(db: Session, slot: int) -> None:
    """Clear sync state when a take is stored or replaced so the dashboard shows rebuild pending."""
    db.execute(delete(EnrolmentSyncState).where(EnrolmentSyncState.slot == slot))


def user_enrolment_summary(db: Session, user_id: uuid.UUID) -> dict[str, Any]:
    """Return whether the user is enrolled and whether the lock has rebuilt with their latest takes."""
    active_slot = db.scalar(
        select(Enrolment.slot)
        .where(Enrolment.user_id == user_id, Enrolment.slot.in_(_complete_slots()))
        .order_by(Enrolment.slot.desc())
        .limit(1)
    )
    if active_slot is None:
        return {
            "enrolled": False,
            "active_slot": None,
            "enrolled_at": None,
            "lock_rebuilt": False,
            "lock_rebuilt_at": None,
        }

    enrolled_at = _as_utc(
        db.scalar(select(func.max(EnrolmentRecording.updated_at)).where(EnrolmentRecording.slot == active_slot))
    )
    sync_state = db.get(EnrolmentSyncState, active_slot)
    synced_at = _as_utc(sync_state.synced_at) if sync_state is not None else None
    lock_rebuilt = synced_at is not None and (enrolled_at is None or synced_at >= enrolled_at)
    return {
        "enrolled": True,
        "active_slot": active_slot,
        "enrolled_at": enrolled_at,
        "lock_rebuilt": lock_rebuilt,
        "lock_rebuilt_at": synced_at if lock_rebuilt else None,
    }


def enrolment_summaries_by_user(db: Session, user_ids: list[uuid.UUID]) -> dict[uuid.UUID, tuple[bool, bool]]:
    """Batch-fetch (enrolled, lock_rebuilt) for a list of users without N+1 queries."""
    if not user_ids:
        return {}
    rows = db.execute(
        select(
            Enrolment.user_id,
            Enrolment.slot,
            func.max(EnrolmentRecording.updated_at).label("enrolled_at"),
            EnrolmentSyncState.synced_at,
        )
        .join(EnrolmentRecording, EnrolmentRecording.slot == Enrolment.slot)
        .outerjoin(EnrolmentSyncState, EnrolmentSyncState.slot == Enrolment.slot)
        .where(Enrolment.user_id.in_(user_ids))
        .group_by(Enrolment.user_id, Enrolment.slot, EnrolmentSyncState.synced_at)
        .having(func.count(EnrolmentRecording.take) == RECORDINGS_PER_ENROLMENT)
        .order_by(Enrolment.slot.desc())
    ).all()

    result: dict[uuid.UUID, tuple[bool, bool]] = {uid: (False, False) for uid in user_ids}
    seen: set[uuid.UUID] = set()
    for uid, _slot, enrolled_at, synced_at in rows:
        if uid is None or uid in seen:
            continue
        seen.add(uid)
        enrolled_utc = _as_utc(enrolled_at)
        synced_utc = _as_utc(synced_at)
        rebuilt = synced_utc is not None and (enrolled_utc is None or synced_utc >= enrolled_utc)
        result[uid] = (True, rebuilt)
    return result
