import asyncio
from dataclasses import dataclass
from typing import Any
import uuid

from fastapi import WebSocket


@dataclass(frozen=True)
class AuthenticatedSocket:
    websocket: WebSocket
    token_id: uuid.UUID
    user_id: uuid.UUID
    role: str


class WebSocketHub:
    """Tracks authenticated WebSocket clients and enforces role-scoped event delivery."""

    def __init__(self) -> None:
        self._clients: dict[WebSocket, AuthenticatedSocket] = {}
        self._lock = asyncio.Lock()

    async def connect(
        self,
        websocket: WebSocket,
        *,
        token_id: uuid.UUID,
        user_id: uuid.UUID,
        role: str,
    ) -> None:
        await websocket.accept()
        async with self._lock:
            self._clients[websocket] = AuthenticatedSocket(
                websocket=websocket,
                token_id=token_id,
                user_id=user_id,
                role=role,
            )

    async def disconnect(self, websocket: WebSocket) -> None:
        async with self._lock:
            self._clients.pop(websocket, None)

    @staticmethod
    def _can_receive(client: AuthenticatedSocket, message: dict[str, Any]) -> bool:
        msg_type = message.get("type")
        if msg_type == "unlock_event":
            if client.role == "admin":
                return True
            event_user_id = message.get("user_id")
            return event_user_id is not None and str(client.user_id) == str(event_user_id)
        if msg_type in ("enrolment_take", "enrolment_try"):
            event_user_id = message.get("user_id")
            return event_user_id is not None and str(client.user_id) == str(event_user_id)
        return True

    async def broadcast(self, message: dict[str, Any]) -> None:
        async with self._lock:
            targets = [c for c in self._clients.values() if self._can_receive(c, message)]

        stale: list[WebSocket] = []
        for client in targets:
            try:
                await client.websocket.send_json(message)
            except Exception:
                stale.append(client.websocket)

        if stale:
            async with self._lock:
                for ws in stale:
                    self._clients.pop(ws, None)

    async def close_for_token(self, token_id: uuid.UUID, code: int = 1008) -> None:
        async with self._lock:
            targets = [c.websocket for c in self._clients.values() if c.token_id == token_id]
            for ws in targets:
                self._clients.pop(ws, None)

        for ws in targets:
            try:
                await ws.close(code=code)
            except Exception:
                pass

    async def close_for_user(self, user_id: uuid.UUID, code: int = 1008) -> None:
        async with self._lock:
            targets = [c.websocket for c in self._clients.values() if c.user_id == user_id]
            for ws in targets:
                self._clients.pop(ws, None)

        for ws in targets:
            try:
                await ws.close(code=code)
            except Exception:
                pass

    @property
    def connection_count(self) -> int:
        return len(self._clients)
