import asyncio
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import secrets
import time
from typing import Any
import uuid

from fastapi import WebSocket


class WandBusyError(Exception):
    """Raised when a second gesture capture is requested while one is already live."""


@dataclass
class ActiveCapture:
    token: str
    owner_token_id: uuid.UUID
    owner_user_id: uuid.UUID
    expires_monotonic: float
    expires_at: datetime
    websocket: WebSocket | None = None
    expiry_handle: asyncio.TimerHandle | None = None
    enrolment_slot: int | None = None  # set while this reservation is an enrolment (ADR 0009)


class GestureCaptureManager:
    """Manages exclusive, short-lived wand gesture capture sessions (one wand = one capture)."""

    def __init__(self, ttl_seconds: float = 60.0) -> None:
        self._ttl_seconds = ttl_seconds
        self._active: ActiveCapture | None = None
        self._lock = asyncio.Lock()

    def _is_expired(self, capture: ActiveCapture | None) -> bool:
        return capture is None or time.monotonic() >= capture.expires_monotonic

    async def _expire_active_locked(self) -> WebSocket | None:
        capture = self._active
        if capture is None:
            return None
        if capture.expiry_handle is not None:
            capture.expiry_handle.cancel()
        ws = capture.websocket
        self._active = None
        return ws

    async def _close_socket_quietly(self, ws: WebSocket | None, code: int = 1008, reason: str = "") -> None:
        if ws is None:
            return
        try:
            await ws.close(code=code, reason=reason)
        except Exception:
            pass

    async def _expire_if_matching(self, token: str) -> None:
        ws_to_close: WebSocket | None = None
        async with self._lock:
            if self._active is not None and self._active.token == token:
                ws_to_close = await self._expire_active_locked()
        await self._close_socket_quietly(ws_to_close, code=1008, reason="Capture expired")

    async def start_capture(
        self,
        *,
        owner_token_id: uuid.UUID,
        owner_user_id: uuid.UUID,
        ttl_seconds: float | None = None,
    ) -> dict[str, Any]:
        ttl = self._ttl_seconds if ttl_seconds is None else ttl_seconds
        stale_ws: WebSocket | None = None
        async with self._lock:
            if self._active is not None:
                if self._is_expired(self._active):
                    stale_ws = await self._expire_active_locked()
                else:
                    raise WandBusyError("wand busy")

            token = secrets.token_urlsafe(24)
            now_mono = time.monotonic()
            expires_at = datetime.now(timezone.utc) + timedelta(seconds=ttl)

            loop = asyncio.get_running_loop()
            expiry_handle = loop.call_later(
                ttl,
                lambda t=token: asyncio.create_task(self._expire_if_matching(t)),
            )

            self._active = ActiveCapture(
                token=token,
                owner_token_id=owner_token_id,
                owner_user_id=owner_user_id,
                expires_monotonic=now_mono + ttl,
                expires_at=expires_at,
                websocket=None,
                expiry_handle=expiry_handle,
            )

        await self._close_socket_quietly(stale_ws, code=1008, reason="Capture expired")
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
        ws_to_close: WebSocket | None = None
        stopped = False
        async with self._lock:
            if self._active is not None and secrets.compare_digest(self._active.token, token):
                ws_to_close = await self._expire_active_locked()
                stopped = True
        await self._close_socket_quietly(ws_to_close, code=1000, reason="Capture stopped")
        return stopped

    async def stop_for_token(self, owner_token_id: uuid.UUID) -> None:
        ws_to_close: WebSocket | None = None
        async with self._lock:
            if self._active is not None and self._active.owner_token_id == owner_token_id:
                ws_to_close = await self._expire_active_locked()
        await self._close_socket_quietly(ws_to_close, code=1008, reason="Session revoked")

    async def stop_for_user(self, owner_user_id: uuid.UUID) -> None:
        ws_to_close: WebSocket | None = None
        async with self._lock:
            if self._active is not None and self._active.owner_user_id == owner_user_id:
                ws_to_close = await self._expire_active_locked()
        await self._close_socket_quietly(ws_to_close, code=1008, reason="Account deleted")

    async def attach_socket(self, token: str | None, websocket: WebSocket) -> bool:
        if not token:
            return False

        stale_ws: WebSocket | None = None
        accepted = False
        async with self._lock:
            if self._active is not None and self._is_expired(self._active):
                stale_ws = await self._expire_active_locked()

            if (
                self._active is not None
                and secrets.compare_digest(self._active.token, token)
                and self._active.websocket is None
            ):
                await websocket.accept()
                self._active.websocket = websocket
                accepted = True

        await self._close_socket_quietly(stale_ws, code=1008, reason="Capture expired")
        return accepted

    async def detach_socket(self, token: str, websocket: WebSocket) -> None:
        async with self._lock:
            if (
                self._active is not None
                and secrets.compare_digest(self._active.token, token)
                and self._active.websocket is websocket
            ):
                if self._active.expiry_handle is not None:
                    self._active.expiry_handle.cancel()
                self._active = None

    async def deliver_gesture(self, event: dict[str, Any]) -> bool:
        target_ws: WebSocket | None = None
        expired_ws: WebSocket | None = None

        async with self._lock:
            if self._active is None:
                return False
            if self._is_expired(self._active):
                expired_ws = await self._expire_active_locked()
            else:
                target_ws = self._active.websocket

        if expired_ws is not None:
            await self._close_socket_quietly(expired_ws, code=1008, reason="Capture expired")
            return False

        if target_ws is None:
            return False

        try:
            await target_ws.send_json(event)
            return True
        except Exception:
            async with self._lock:
                if self._active is not None and self._active.websocket is target_ws:
                    if self._active.expiry_handle is not None:
                        self._active.expiry_handle.cancel()
                    self._active = None
            return False

    async def stop_all(self) -> None:
        ws_to_close: WebSocket | None = None
        async with self._lock:
            ws_to_close = await self._expire_active_locked()
        await self._close_socket_quietly(ws_to_close, code=1001, reason="Server shutting down")
