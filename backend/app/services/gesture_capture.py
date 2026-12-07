import asyncio
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
import secrets
import time
from typing import Any, Callable
import uuid

from app.services.enrolment import RECORDINGS_PER_ENROLMENT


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
    # What the lock says of each hold before any take is uploaded: pending, recorded, again or unlike
    tries: list[str] = field(default_factory=lambda: ["pending"] * RECORDINGS_PER_ENROLMENT)
    try_result: str | None = None  # the last TRY word, such as "common" or "agreed"


class GestureCaptureManager:
    """Hands out exclusive, short-lived reservations of the wand (one wand = one reservation).

    A reservation lapses on its own once its TTL passes: every reader checks the expiry, so no
    timer is needed to clear it.
    """

    def __init__(self) -> None:
        self._active: ActiveCapture | None = None
        self._lock = asyncio.Lock()
        # The lock records the takes, so it must hear when an enrolment ends; create_app sends ENROL STOP.
        self.on_enrolment_released: Callable[[], object] = lambda: None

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
                "enrolment_slot": self._active.enrolment_slot,
                "expires_at": self._active.expires_at,
                "take_feedback": {k: dict(v) for k, v in self._active.take_feedback.items()},
                "tries": list(self._active.tries),
                "try_result": self._active.try_result,
            }

    async def record_try_feedback(self, slot: int, result: str, n: int) -> uuid.UUID | None:
        """Apply one TRY line (interface 4) to the active enrolment and return its owning user_id.

        n is 1-5. A line for another slot, or when nothing is enrolling, is stale and ignored."""
        async with self._lock:
            active = self._active
            if self._is_expired(active) or active is None or active.enrolment_slot != slot:
                return None
            if result == "taken":
                active.tries[n - 1] = "recorded"
            elif result == "again":
                active.tries[n - 1] = "again"
            elif result == "redo":  # all five were held; this one is unlike the rest
                active.tries[:] = ["recorded"] * RECORDINGS_PER_ENROLMENT
                active.tries[n - 1] = "unlike"
            elif result == "common":
                active.tries[:] = ["pending"] * RECORDINGS_PER_ENROLMENT
            elif result == "agreed":
                active.tries[:] = ["recorded"] * RECORDINGS_PER_ENROLMENT
            elif result != "failed":  # failed leaves the tries as they were
                return None
            active.try_result = result
            return active.owner_user_id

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
            self._active.take_feedback[take] = {
                "take": take,
                "status": status,
                "duration_seconds": duration_seconds,
                "reason": reason,
                "timestamp": timestamp,
            }
            return self._active.owner_user_id

    async def _release(self, owns: Callable[[ActiveCapture], bool]) -> bool:
        async with self._lock:
            released = self._active
            if released is None or not owns(released):
                return False
            self._active = None
        if released.enrolment_slot is not None:
            self.on_enrolment_released()
        return True

    async def stop_capture(self, token: str) -> bool:
        return await self._release(lambda c: secrets.compare_digest(c.token, token))

    async def stop_for_token(self, owner_token_id: uuid.UUID) -> None:
        await self._release(lambda c: c.owner_token_id == owner_token_id)

    async def stop_for_user(self, owner_user_id: uuid.UUID) -> None:
        await self._release(lambda c: c.owner_user_id == owner_user_id)

    async def stop_all(self) -> None:
        async with self._lock:
            self._active = None
