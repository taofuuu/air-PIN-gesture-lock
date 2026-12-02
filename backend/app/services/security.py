import hashlib
from typing import Sequence

import bcrypt

MIN_ACCOUNT_PASSWORD_LENGTH = 8


def validate_account_password(password: str) -> str:
    """Validate a web account password (minimum 8 characters, non-blank)."""
    if not isinstance(password, str) or len(password) < MIN_ACCOUNT_PASSWORD_LENGTH:
        raise ValueError(f"Password must be at least {MIN_ACCOUNT_PASSWORD_LENGTH} characters long")
    if not password.strip():
        raise ValueError("Password cannot be whitespace only")
    return password


def _password_digest(password: str) -> bytes:
    """Pre-hash with SHA-256 so arbitrary password lengths work safely with bcrypt."""
    return hashlib.sha256(password.encode("utf-8")).hexdigest().encode("ascii")


def hash_account_password(password: str) -> str:
    validated = validate_account_password(password)
    return bcrypt.hashpw(_password_digest(validated), bcrypt.gensalt()).decode("utf-8")


def verify_account_password(password: str, password_hash: str) -> bool:
    if not isinstance(password, str) or not password:
        return False
    return bcrypt.checkpw(_password_digest(password), password_hash.encode("utf-8"))


def validate_gesture_sequence(sequence: Sequence[int]) -> list[int]:
    """Validate an IoT wand gesture sequence (plain ints >= 0, no -1 unsure)."""
    values = list(sequence)
    if len(values) < 1:
        raise ValueError("Gesture sequence must contain at least 1 gesture")
    for gesture_id in values:
        if isinstance(gesture_id, bool) or not isinstance(gesture_id, int):
            raise ValueError("Every gesture ID must be an integer")
        if gesture_id == -1:
            raise ValueError("Unsure gesture (-1) cannot be stored in a gesture PIN")
        if gesture_id < 0:
            raise ValueError("Gesture IDs must be non-negative integers")
    return values


def _canonical_gesture_digest(sequence: Sequence[int]) -> bytes:
    """Serialize gesture sequence canonically and pre-hash so arbitrary lengths work with bcrypt."""
    validated = validate_gesture_sequence(sequence)
    canonical = ",".join(str(g) for g in validated)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest().encode("ascii")


def hash_gesture_password(sequence: Sequence[int]) -> str:
    digest = _canonical_gesture_digest(sequence)
    return bcrypt.hashpw(digest, bcrypt.gensalt()).decode("utf-8")


def verify_gesture_password(sequence: Sequence[int], password_hash: str) -> bool:
    try:
        digest = _canonical_gesture_digest(sequence)
    except ValueError:
        return False
    return bcrypt.checkpw(digest, password_hash.encode("utf-8"))
