import hashlib
from typing import Sequence

import bcrypt


def validate_gesture_sequence(sequence: Sequence[int]) -> list[int]:
    """Validate an IoT gesture password sequence (plain ints >= 0, no -1 unsure)."""
    values = list(sequence)
    if len(values) < 1:
        raise ValueError("Gesture password must contain at least 1 gesture")
    for gesture_id in values:
        if isinstance(gesture_id, bool) or not isinstance(gesture_id, int):
            raise ValueError("Every gesture ID must be an integer")
        if gesture_id == -1:
            raise ValueError("Unsure gesture (-1) cannot be part of a gesture password")
        if gesture_id < 0:
            raise ValueError("Gesture IDs must be non-negative integers")
    return values


def _canonical_digest(sequence: Sequence[int]) -> bytes:
    """Serialize gesture sequence canonically and pre-hash so arbitrary lengths work with bcrypt."""
    validated = validate_gesture_sequence(sequence)
    canonical = ",".join(str(g) for g in validated)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest().encode("ascii")


def hash_gesture_password(sequence: Sequence[int]) -> str:
    digest = _canonical_digest(sequence)
    return bcrypt.hashpw(digest, bcrypt.gensalt()).decode("utf-8")


def verify_gesture_password(sequence: Sequence[int], password_hash: str) -> bool:
    try:
        digest = _canonical_digest(sequence)
    except ValueError:
        return False
    return bcrypt.checkpw(digest, password_hash.encode("utf-8"))
