import os
import time

from fastapi.testclient import TestClient
import pytest
from sqlalchemy.orm import sessionmaker
from starlette.websockets import WebSocketDisconnect

from app.config import Settings
from app.database import Base, create_db_engine, get_db, init_db
from app.main import create_app
from tests.helpers import force_role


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


def _register_and_login(client: TestClient, username: str, password: str, role: str = "user"):
    reg = client.post("/api/auth/register", json={"username": username, "password": password})
    assert reg.status_code == 201
    if reg.json()["role"] != role:
        force_role(client, username, role)
    login = client.post("/api/auth/login", json={"username": username, "password": password})
    assert login.status_code == 200
    token = login.json()["token_id"]
    return {"Authorization": f"Bearer {token}"}, token


def _assert_ws_refused_1008(client: TestClient, url: str) -> None:
    with client.websocket_connect(url) as ws:
        with pytest.raises(WebSocketDisconnect) as exc_info:
            ws.receive_json()
        assert exc_info.value.code == 1008


def test_gesture_capture_requires_signed_in_session():
    app, engine = _make_client(ttl_seconds=60.0)
    try:
        with TestClient(app) as client:
            assert client.post("/api/gesture-capture").status_code == 401
            assert client.delete("/api/gesture-capture/some-token").status_code == 401
    finally:
        Base.metadata.drop_all(bind=engine)
        engine.dispose()


def test_only_live_capture_socket_receives_gestures_never_ws_events():
    app, engine = _make_client(ttl_seconds=60.0)
    try:
        with TestClient(app) as client:
            admin_headers, admin_token = _register_and_login(client, "admin_watch", "adminpass1", role="admin")

            _assert_ws_refused_1008(client, "/ws/gestures")
            _assert_ws_refused_1008(client, "/ws/gestures?capture=bogus-token")

            cap = client.post("/api/gesture-capture", headers=admin_headers)
            assert cap.status_code == 201
            capture_token = cap.json()["capture_token"]

            with (
                client.websocket_connect(f"/ws/events?token={admin_token}") as ws_events,
                client.websocket_connect(f"/ws/gestures?capture={capture_token}") as ws_gestures,
            ):
                _assert_ws_refused_1008(client, f"/ws/gestures?capture={capture_token}")

                app.state.mqtt_bridge.handle_incoming_message("wand/events", "GESTURE 3")
                app.state.mqtt_bridge.handle_incoming_message("wand/status", "online")

                g_msg = ws_gestures.receive_json()
                assert g_msg["type"] == "gesture"
                assert g_msg["gesture_id"] == 3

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
            headers, _token = _register_and_login(client, "alice", "alicepass1", role="user")

            first = client.post("/api/gesture-capture", headers=headers)
            assert first.status_code == 201
            token1 = first.json()["capture_token"]

            second = client.post("/api/gesture-capture", headers=headers)
            assert second.status_code == 409
            assert second.json()["detail"] == "wand busy"

            stop_res = client.delete(f"/api/gesture-capture/{token1}", headers=headers)
            assert stop_res.status_code == 200

            third = client.post("/api/gesture-capture", headers=headers)
            assert third.status_code == 201
            token3 = third.json()["capture_token"]

            with client.websocket_connect(f"/ws/gestures?capture={token3}"):
                assert client.post("/api/gesture-capture", headers=headers).status_code == 409

            assert client.post("/api/gesture-capture", headers=headers).status_code == 201
    finally:
        Base.metadata.drop_all(bind=engine)
        engine.dispose()


def test_expired_capture_stops_receiving_gestures_and_allows_new_capture():
    app, engine = _make_client(ttl_seconds=0.15)
    try:
        with TestClient(app) as client:
            headers, _token = _register_and_login(client, "alice", "alicepass1", role="user")
            cap = client.post("/api/gesture-capture", headers=headers)
            assert cap.status_code == 201
            token = cap.json()["capture_token"]

            with client.websocket_connect(f"/ws/gestures?capture={token}") as ws:
                app.state.mqtt_bridge.handle_incoming_message("wand/events", "GESTURE 1")
                assert ws.receive_json()["gesture_id"] == 1

                time.sleep(0.25)

                app.state.mqtt_bridge.handle_incoming_message("wand/events", "GESTURE 2")
                with pytest.raises(WebSocketDisconnect) as exc_info:
                    ws.receive_json()
                assert exc_info.value.code == 1008

            assert client.post("/api/gesture-capture", headers=headers).status_code == 201
    finally:
        Base.metadata.drop_all(bind=engine)
        engine.dispose()


def test_logout_and_account_deletion_release_active_capture():
    app, engine = _make_client(ttl_seconds=60.0)
    try:
        with TestClient(app) as client:
            alice_headers, _alice_token = _register_and_login(client, "alice", "alicepass1", role="user")
            bob_headers, _bob_token = _register_and_login(client, "bob", "bobpass123", role="user")
            carol_headers, _carol_token = _register_and_login(client, "carol", "carolpass1", role="user")

            # Alice starts a capture and attaches a WebSocket
            cap_a = client.post("/api/gesture-capture", headers=alice_headers)
            assert cap_a.status_code == 201
            token_a = cap_a.json()["capture_token"]

            with client.websocket_connect(f"/ws/gestures?capture={token_a}") as ws_a:
                # While Alice holds the wand, Bob gets 409 wand busy
                assert client.post("/api/gesture-capture", headers=bob_headers).status_code == 409

                # Alice logs out -> her capture stops and her socket closes
                assert client.post("/api/auth/logout", headers=alice_headers).status_code == 200
                with pytest.raises(WebSocketDisconnect) as exc_info:
                    ws_a.receive_json()
                assert exc_info.value.code == 1008

            # Bob can immediately acquire the wand without waiting for TTL
            cap_b = client.post("/api/gesture-capture", headers=bob_headers)
            assert cap_b.status_code == 201
            token_b = cap_b.json()["capture_token"]

            with client.websocket_connect(f"/ws/gestures?capture={token_b}") as ws_b:
                assert client.post("/api/gesture-capture", headers=carol_headers).status_code == 409

                # Bob deletes his account -> capture stops and Carol can acquire immediately
                assert client.delete("/api/users/me", headers=bob_headers).status_code == 200
                with pytest.raises(WebSocketDisconnect) as exc_info:
                    ws_b.receive_json()
                assert exc_info.value.code == 1008

            assert client.post("/api/gesture-capture", headers=carol_headers).status_code == 201
    finally:
        Base.metadata.drop_all(bind=engine)
        engine.dispose()
