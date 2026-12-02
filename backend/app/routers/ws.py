from fastapi import APIRouter, Query, WebSocket, WebSocketDisconnect

from app.dependencies import validate_session_token
from app.services.gesture_capture import GestureCaptureManager
from app.services.ws_hub import WebSocketHub

router = APIRouter(tags=["websocket"])


@router.websocket("/ws/events")
async def events_websocket(
    websocket: WebSocket,
    token: str | None = Query(default=None),
) -> None:
    db = websocket.app.state.session_factory()
    try:
        session = validate_session_token(token, db)
        if session is None:
            await websocket.accept()
            await websocket.close(code=1008, reason="Invalid, expired, or revoked session token")
            return
        token_id = session.token_id
        user_id = session.user_id
        role = session.user.role
    finally:
        db.close()

    ws_hub: WebSocketHub = websocket.app.state.ws_hub
    await ws_hub.connect(websocket, token_id=token_id, user_id=user_id, role=role)
    try:
        while True:
            # Keep the socket open; ignore client keepalive pings/messages.
            await websocket.receive_text()
    except WebSocketDisconnect:
        await ws_hub.disconnect(websocket)
    except Exception:
        await ws_hub.disconnect(websocket)


@router.websocket("/ws/gestures")
async def gestures_websocket(
    websocket: WebSocket,
    capture: str | None = Query(default=None),
) -> None:
    manager: GestureCaptureManager = websocket.app.state.gesture_capture
    attached = await manager.attach_socket(capture, websocket)
    if not attached:
        await websocket.accept()
        await websocket.close(code=1008, reason="Invalid, expired, or inactive capture token")
        return

    try:
        while True:
            await websocket.receive_text()
    except WebSocketDisconnect:
        await manager.detach_socket(capture, websocket)
    except Exception:
        await manager.detach_socket(capture, websocket)
