import asyncio
from dataclasses import dataclass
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


class GestureCaptureManager:
    """Hands out exclusive, short-lived reservations of the wand (one wand = one reservation).

    A reservation lapses on its own once its TTL passes: every reader checks the expiry, so no
    timer is needed to clear it.
    """

    def __init__(self, ttl_seconds: float = 60.0) -> None:
        self._ttl_seconds = ttl_seconds
        self._active: ActiveCapture | None = None
        self._lock = asyncio.Lock()

    def _is_expired(self, capture: ActiveCapture | None) -> bool:
        return capture is None or time.monotonic() >= capture.expires_monotonic

    async def start_capture(
        self,
        *,
        owner_token_id: uuid.UUID,
        owner_user_id: uuid.UUID,
        ttl_seconds: float | None = None,
    ) -> dict[str, Any]:
        ttl = self._ttl_seconds if ttl_seconds is None else ttl_seconds
        async with self._lock:
            if not self._is_expired(self._active):
                raise WandBusyError("wand busy")

            token = secrets.token_urlsafe(24)
            expires_at = datetime.now(timezone.utc) + timedelta(seconds=ttl)
            self._active = ActiveCapture(
                token=token,
                owner_token_id=owner_token_id,
                owner_user_id=owner_user_id,
                expires_monotonic=time.monotonic() + ttl,
                expires_at=expires_at,
            )

        return {
            "capture_token": token,
            "expires_in_seconds": ttl,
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
