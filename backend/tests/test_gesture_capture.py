import os
import time

from fastapi.testclient import TestClient
import pytest
from sqlalchemy.orm import sessionmaker
from starlette.websockets import WebSocketDisconnect

from app.config import Settings
from app.database import Base, create_db_engine, get_db, init_db
from app.main import create_app


def _make_client(ttl_seconds: float = 60.0):
    test_url = os.getenv("TEST_DATABASE_URL", "sqlite:///:memory:")
    test_engine = create_db_engine(test_url)
    init_db(test_engine)
    TestingSessionLocal = sessionmaker(
        bind=test_engine, autoflush=False, autocommit=False, expire_on_commit=False
    )

    settings = Settings(
        database_url=test_url,
        mqtt_enabled=False,
        auto_create_tables=False,
        door_unlock_duration_seconds=0,
        gesture_capture_ttl_seconds=ttl_seconds,
    )
    app = create_app(settings_override=settings, session_factory=TestingSessionLocal)

    def _override_get_db():
        db = TestingSessionLocal()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = _override_get_db
    return app, test_engine


def _assert_ws_refused_1008(client: TestClient, url: str) -> None:
    with client.websocket_connect(url) as ws:
        with pytest.raises(WebSocketDisconnect) as exc_info:
            ws.receive_json()
        assert exc_info.value.code == 1008


def test_only_live_capture_socket_receives_gestures_never_ws_events():
    app, engine = _make_client(ttl_seconds=60.0)
    try:
        with TestClient(app) as client:
            # Sign in an admin on /ws/events — even admin must NOT receive gesture passwords
            assert client.post(
                "/api/auth/register",
                json={"username": "admin_watch", "gesture_sequence": [0], "role": "admin"},
            ).status_code == 201
            admin_token = client.post(
                "/api/auth/login",
                json={"username": "admin_watch", "gesture_sequence": [0]},
            ).json()["token_id"]

            # Without starting a capture, /ws/gestures refuses connections with 1008
            _assert_ws_refused_1008(client, "/ws/gestures")
            _assert_ws_refused_1008(client, "/ws/gestures?capture=bogus-token")

            cap = client.post("/api/gesture-capture")
            assert cap.status_code == 201
            capture_token = cap.json()["capture_token"]

            with (
                client.websocket_connect(f"/ws/events?token={admin_token}") as ws_events,
                client.websocket_connect(f"/ws/gestures?capture={capture_token}") as ws_gestures,
            ):
                # A second socket trying to hijack the same live capture is refused
                _assert_ws_refused_1008(client, f"/ws/gestures?capture={capture_token}")

                app.state.mqtt_bridge.handle_incoming_message("wand/events", "GESTURE 3")
                app.state.mqtt_bridge.handle_incoming_message("wand/status", "online")

                # Only ws_gestures gets the gesture
                g_msg = ws_gestures.receive_json()
                assert g_msg["type"] == "gesture"
                assert g_msg["gesture_id"] == 3

                # ws_events receives device_status directly (zero gesture messages before it)
                e_msg = ws_events.receive_json()
                assert e_msg["type"] == "device_status"
                assert e_msg["device_online"] is True
    finally:
        Base.metadata.drop_all(bind=engine)
        engine.dispose()


def test_second_capture_while_live_returns_409_wand_busy_and_stop_releases():
    app, engine = _make_client(ttl_seconds=60.0)
    try:
        with TestClient(app) as client:
            first = client.post("/api/gesture-capture")
            assert first.status_code == 201
            token1 = first.json()["capture_token"]

            # Second capture while first is live -> 409 "wand busy"
            second = client.post("/api/gesture-capture")
            assert second.status_code == 409
            assert second.json()["detail"] == "wand busy"

            # Explicit DELETE releases the wand
            stop_res = client.delete(f"/api/gesture-capture/{token1}")
            assert stop_res.status_code == 200

            # Now a new capture succeeds
            third = client.post("/api/gesture-capture")
            assert third.status_code == 201
            token3 = third.json()["capture_token"]

            # Connecting and closing the capture socket also releases the wand
            with client.websocket_connect(f"/ws/gestures?capture={token3}"):
                busy = client.post("/api/gesture-capture")
                assert busy.status_code == 409

            fourth = client.post("/api/gesture-capture")
            assert fourth.status_code == 201
    finally:
        Base.metadata.drop_all(bind=engine)
        engine.dispose()


def test_expired_capture_stops_receiving_gestures_and_allows_new_capture():
    app, engine = _make_client(ttl_seconds=0.15)
    try:
        with TestClient(app) as client:
            cap = client.post("/api/gesture-capture")
            assert cap.status_code == 201
            token = cap.json()["capture_token"]

            with client.websocket_connect(f"/ws/gestures?capture={token}") as ws:
                app.state.mqtt_bridge.handle_incoming_message("wand/events", "GESTURE 1")
                assert ws.receive_json()["gesture_id"] == 1

                # Wait for capture TTL to expire
                time.sleep(0.25)

                # Gesture sent after expiry is NOT delivered; expired socket is closed (1008)
                app.state.mqtt_bridge.handle_incoming_message("wand/events", "GESTURE 2")
                with pytest.raises(WebSocketDisconnect) as exc_info:
                    ws.receive_json()
                assert exc_info.value.code == 1008

            # After expiry, a new capture can be started immediately
            fresh = client.post("/api/gesture-capture")
            assert fresh.status_code == 201
    finally:
        Base.metadata.drop_all(bind=engine)
        engine.dispose()
