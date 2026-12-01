from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from app.services.ws_hub import WebSocketHub

router = APIRouter(tags=["websocket"])


@router.websocket("/ws/events")
async def events_websocket(websocket: WebSocket) -> None:
    ws_hub: WebSocketHub = websocket.app.state.ws_hub
    await ws_hub.connect(websocket)
    try:
        while True:
            # Keep the socket open; ignore client keepalive pings/messages.
            await websocket.receive_text()
    except WebSocketDisconnect:
        await ws_hub.disconnect(websocket)
    except Exception:
        await ws_hub.disconnect(websocket)
