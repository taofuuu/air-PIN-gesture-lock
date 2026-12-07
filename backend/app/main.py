import asyncio
from contextlib import asynccontextmanager
import logging
from typing import Any, Callable

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.database import SessionLocal, init_db
from app.models import UnlockLog
from app.routers import admin, auth, device, enrolment, gesture_capture, health, lock, users, ws
from app.services.enrolment import mark_slots_synced_if_complete, retired_slots, user_for_slot
from app.services.gesture_capture import GestureCaptureManager
from app.services.lock_state import LockStateTracker
from app.services.login_guard import LoginGuard
from app.services.mqtt_bridge import MqttBridgeService
from app.services.ws_hub import WebSocketHub

logger = logging.getLogger(__name__)


def create_app(
    settings_override: Settings | None = None,
    session_factory: Callable[[], Session] | None = None,
) -> FastAPI:
    settings = settings_override or get_settings()
    db_session_factory = session_factory or SessionLocal
    ws_hub = WebSocketHub()
    capture_manager = GestureCaptureManager()
    lock_state = LockStateTracker(unlock_duration_seconds=settings.door_unlock_duration_seconds)
    loop_holder: dict[str, asyncio.AbstractEventLoop | None] = {"loop": None}

    def _schedule_broadcast(message: dict[str, Any]) -> None:
        loop = loop_holder["loop"]
        if loop is not None and loop.is_running():
            asyncio.run_coroutine_threadsafe(ws_hub.broadcast(message), loop)

    def _on_auto_relock(state: dict[str, Any]) -> None:
        _schedule_broadcast(
            {
                "type": "device_status",
                "device_online": state["device_online"],
                "door_state": state["door_state"],
                "last_updated": state["last_updated"].isoformat(),
            }
        )

    lock_state.set_on_state_change(_on_auto_relock)

    async def _note_enrolment_try(event: dict[str, Any]) -> None:
        owner_user_id = await capture_manager.record_try_feedback(event["slot"], event["result"], event["try"])
        if owner_user_id is not None:  # only the user enrolling hears it (WebSocketHub._can_receive)
            await ws_hub.broadcast({**event, "user_id": str(owner_user_id)})

    def _handle_hardware_event(event: dict[str, Any]) -> None:
        event_kind = event.get("type")
        if event_kind == "device_status":
            state = lock_state.set_device_online(bool(event.get("device_online")))
            event["door_state"] = state["door_state"]
            event["last_updated"] = state["last_updated"].isoformat()
            return

        if event_kind == "enrolment_try":  # the paho thread: hand it to the event loop
            loop = loop_holder["loop"]
            if loop is not None and loop.is_running():
                asyncio.run_coroutine_threadsafe(_note_enrolment_try(event), loop)
            return

        def _record_synced(slots: list[int], source_label: str) -> None:
            if not slots:
                return
            db = db_session_factory()
            try:
                synced_at = mark_slots_synced_if_complete(db, slots)
                if synced_at is not None:
                    db.commit()
                    _schedule_broadcast(
                        {
                            "type": "lock_rebuilt",
                            "synced_at": synced_at.isoformat(),
                        }
                    )
            except SQLAlchemyError as exc:
                db.rollback()
                logger.warning("Failed to record slot sync from %s event: %s", source_label, exc)
            finally:
                db.close()

        if event_kind == "rebuild_done":
            _record_synced(lock_state.take_pending_rebuild_slots(), "REBUILD DONE")
            return

        if event_kind == "match":
            slot = event.get("slot")
            if slot is not None:
                _record_synced([int(slot)], "MATCH")
            return

        if event_kind == "unlock_event":
            db = db_session_factory()
            try:
                slot = event.get("matched_slot")
                user = user_for_slot(db, slot) if slot is not None else None
                log_entry = UnlockLog(
                    user_id=user.id if user is not None else None,
                    event_type=event["event_type"],
                    source=event["source"],
                    success=bool(event["success"]),
                )
                db.add(log_entry)
                db.commit()
                db.refresh(log_entry)
                event["id"] = log_entry.id
                event["user_id"] = str(user.id) if user is not None else None
                event["username"] = user.username if user is not None else None
                event["created_at"] = log_entry.created_at.isoformat()
            except SQLAlchemyError as exc:
                db.rollback()
                logger.warning("Failed to persist hardware unlock event: %s", exc)
            finally:
                db.close()

            if event.get("event_type") == "UNLOCK_OK":
                state = lock_state.mark_unlocked()
                _schedule_broadcast(
                    {
                        "type": "device_status",
                        "device_online": state["device_online"],
                        "door_state": state["door_state"],
                        "last_updated": state["last_updated"].isoformat(),
                    }
                )

    def _retired_slots() -> list[int]:
        with db_session_factory() as db:
            return retired_slots(db)

    mqtt_bridge = MqttBridgeService(
        settings=settings,
        ws_hub=ws_hub,
        on_parsed_event=_handle_hardware_event,
        retired_slots=_retired_slots,
    )
    capture_manager.on_enrolment_released = lambda: mqtt_bridge.publish_command("ENROL STOP")

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        if settings.auto_create_tables:
            try:
                init_db()
            except SQLAlchemyError as exc:
                logger.warning("Skipping startup table creation (database unreachable): %s", exc)
        running_loop = asyncio.get_running_loop()
        loop_holder["loop"] = running_loop
        mqtt_bridge.start(running_loop)
        try:
            yield
        finally:
            await capture_manager.stop_all()
            lock_state.stop()
            mqtt_bridge.stop()
            loop_holder["loop"] = None

    app = FastAPI(
        title="Air PIN Gesture Lock API",
        version="0.3.0",
        lifespan=lifespan,
    )
    app.state.settings = settings
    app.state.ws_hub = ws_hub
    app.state.gesture_capture = capture_manager
    app.state.mqtt_bridge = mqtt_bridge
    app.state.lock_state = lock_state
    app.state.login_guard = LoginGuard()
    app.state.session_factory = db_session_factory

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    app.include_router(health.router)
    app.include_router(auth.router)
    app.include_router(gesture_capture.router)
    app.include_router(enrolment.router)
    app.include_router(device.router)
    app.include_router(users.router)
    app.include_router(admin.router)
    app.include_router(lock.router)
    app.include_router(ws.router)
    return app


app = create_app()
