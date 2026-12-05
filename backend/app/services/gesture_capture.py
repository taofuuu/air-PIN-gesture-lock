import asyncio
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
import secrets
import time
from typing import Any
import uuid


class WandBusyError(Exception):
    """Raised when a second wand reservation is requested while one is already live."""


@dataclass
class ActiveCapture:
    token: str
    owner_token_id: uuid.UUID
    owner_user_id: uuid.UUID
    expires_monotonic: float
    expires_at: datetime
    enrolment_slot: int | None = None  # set while this reservation is an enrolment (ADR 0009)
    take_feedback: dict[int, dict[str, Any]] = field(default_factory=dict)
    last_take_event: dict[str, Any] | None = None


class GestureCaptureManager:
    """Hands out exclusive, short-lived reservations of the wand (one wand = one reservation).

    A reservation lapses on its own once its TTL passes: every reader checks the expiry, so no
    timer is needed to clear it.
    """

    def __init__(self) -> None:
        self._active: ActiveCapture | None = None
        self._lock = asyncio.Lock()

    def _is_expired(self, capture: ActiveCapture | None) -> bool:
        return capture is None or time.monotonic() >= capture.expires_monotonic

    async def start_capture(
        self,
        *,
        owner_token_id: uuid.UUID,
        owner_user_id: uuid.UUID,
        ttl_seconds: float,
    ) -> dict[str, Any]:
        async with self._lock:
            if not self._is_expired(self._active):
                raise WandBusyError("wand busy")

            token = secrets.token_urlsafe(24)
            expires_at = datetime.now(timezone.utc) + timedelta(seconds=ttl_seconds)
            self._active = ActiveCapture(
                token=token,
                owner_token_id=owner_token_id,
                owner_user_id=owner_user_id,
                expires_monotonic=time.monotonic() + ttl_seconds,
                expires_at=expires_at,
            )

        return {
            "capture_token": token,
            "expires_in_seconds": ttl_seconds,
            "expires_at": expires_at,
        }

    async def set_enrolment_slot(self, token: str, slot: int) -> None:
        async with self._lock:
            if self._active is not None and self._active.token == token:
                self._active.enrolment_slot = slot

    async def enrolment_slot_holding_wand(self) -> int | None:
        """The slot of the enrolment holding the wand right now, if any."""
        async with self._lock:
            if self._is_expired(self._active):
                return None
            return self._active.enrolment_slot

    async def active_snapshot(self) -> dict[str, Any] | None:
        """Return safe metadata about the live wand reservation, if any (never the capture token)."""
        async with self._lock:
            if self._is_expired(self._active):
                return None
            assert self._active is not None
            return {
                "owner_user_id": self._active.owner_user_id,
                "owner_token_id": self._active.owner_token_id,
                "enrolment_slot": self._active.enrolment_slot,
                "expires_at": self._active.expires_at,
                "take_feedback": {k: dict(v) for k, v in self._active.take_feedback.items()},
                "last_take_event": dict(self._active.last_take_event)
                if self._active.last_take_event is not None
                else None,
            }

    async def record_take_feedback(
        self,
        slot: int,
        take: int,
        *,
        status: str,
        duration_seconds: float | None = None,
        reason: str | None = None,
        timestamp: str,
    ) -> uuid.UUID | None:
        """Record an accepted or refused take on the active enrolment and return its owning user_id."""
        async with self._lock:
            if self._is_expired(self._active) or self._active is None or self._active.enrolment_slot != slot:
                return None
            entry = {
                "take": take,
                "status": status,
                "duration_seconds": duration_seconds,
                "reason": reason,
                "timestamp": timestamp,
            }
            self._active.take_feedback[take] = entry
            self._active.last_take_event = dict(entry)
            return self._active.owner_user_id

    async def stop_capture(self, token: str) -> bool:
        async with self._lock:
            if self._active is not None and secrets.compare_digest(self._active.token, token):
                self._active = None
                return True
        return False

    async def stop_for_token(self, owner_token_id: uuid.UUID) -> None:
        async with self._lock:
            if self._active is not None and self._active.owner_token_id == owner_token_id:
                self._active = None

    async def stop_for_user(self, owner_user_id: uuid.UUID) -> None:
        async with self._lock:
            if self._active is not None and self._active.owner_user_id == owner_user_id:
                self._active = None

    async def stop_all(self) -> None:
        async with self._lock:
            self._active = None
