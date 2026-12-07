from datetime import datetime, timedelta, timezone
import os
import uuid

from fastapi.testclient import TestClient
import pytest
from sqlalchemy.orm import sessionmaker
from starlette.websockets import WebSocketDisconnect

from app.config import Settings
from app.database import Base, create_db_engine, get_db, init_db
from app.main import create_app
from app.models import UserSession
from tests.helpers import force_role


@pytest.fixture()
def api_client():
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
    )
    app = create_app(settings_override=settings, session_factory=TestingSessionLocal)

    def _override_get_db():
        db = TestingSessionLocal()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = _override_get_db

    with TestClient(app) as client:
        yield client, TestingSessionLocal, app

    Base.metadata.drop_all(bind=test_engine)
    test_engine.dispose()


def _register_and_login(client: TestClient, username: str, seq: list[int], role: str = "user"):
    reg = client.post(
        "/api/auth/register",
        json={"username": username, "password": f"{username}_pass123"},
    )
    assert reg.status_code == 201
    body = reg.json()
    if body["role"] != role:
        force_role(client, username, role)
        body["role"] = role
    login = client.post(
        "/api/auth/login",
        json={"username": username, "password": f"{username}_pass123"},
    )
    assert login.status_code == 200
    token = login.json()["token_id"]
    return body, {"Authorization": f"Bearer {token}"}, token


def _assert_ws_refused_1008(client: TestClient, url: str) -> None:
    with client.websocket_connect(url) as ws:
        with pytest.raises(WebSocketDisconnect) as exc_info:
            ws.receive_json()
        assert exc_info.value.code == 1008


def test_ws_events_refuses_missing_invalid_expired_and_revoked_tokens(api_client):
    client, SessionMaker, _app = api_client

    # Missing or malformed token
    _assert_ws_refused_1008(client, "/ws/events")
    _assert_ws_refused_1008(client, "/ws/events?token=not-a-uuid")
    _assert_ws_refused_1008(client, f"/ws/events?token={uuid.uuid4()}")

    # Revoked token (after logout)
    _u1, h1, t1 = _register_and_login(client, "alice", [0], role="user")
    assert client.post("/api/auth/logout", headers=h1).status_code == 200
    _assert_ws_refused_1008(client, f"/ws/events?token={t1}")

    # Expired token
    _u2, _h2, t2 = _register_and_login(client, "bob", [1], role="user")
    with SessionMaker() as db:
        row = db.get(UserSession, uuid.UUID(t2))
        row.expires_at = datetime.now(timezone.utc) - timedelta(minutes=5)
        db.commit()
    _assert_ws_refused_1008(client, f"/ws/events?token={t2}")


def test_ws_events_scopes_unlock_events_by_role_while_sharing_device_status(api_client, monkeypatch):
    client, _SessionMaker, app = api_client
    monkeypatch.setattr(app.state.mqtt_bridge, "publish_command", lambda _cmd: True)

    _alice, alice_headers, alice_token = _register_and_login(client, "alice", [0], role="user")
    _bob, bob_headers, bob_token = _register_and_login(client, "bob", [1], role="user")
    _admin, _admin_headers, admin_token = _register_and_login(client, "boss", [2], role="admin")

    with (
        client.websocket_connect(f"/ws/events?token={alice_token}") as ws_alice,
        client.websocket_connect(f"/ws/events?token={bob_token}") as ws_bob,
        client.websocket_connect(f"/ws/events?token={admin_token}") as ws_admin,
    ):
        # Bob unlocks: Alice gets device_status ONLY; Bob & Admin get device_status + unlock_event
        assert client.post("/api/lock/unlock", headers=bob_headers).status_code == 200

        # Follow up with a device_status marker so we can verify Alice received NO unlock_event in between
        app.state.mqtt_bridge.handle_incoming_message("wand/status", "online")

        alice_m1 = ws_alice.receive_json()
        alice_m2 = ws_alice.receive_json()
        assert alice_m1["type"] == "device_status"
        assert alice_m2["type"] == "device_status"
        assert alice_m2["device_online"] is True

        bob_msgs = [ws_bob.receive_json(), ws_bob.receive_json(), ws_bob.receive_json()]
        bob_unlocks = [m for m in bob_msgs if m["type"] == "unlock_event"]
        assert len(bob_unlocks) == 1
        assert bob_unlocks[0]["username"] == "bob"

        admin_msgs = [ws_admin.receive_json(), ws_admin.receive_json(), ws_admin.receive_json()]
        admin_unlocks = [m for m in admin_msgs if m["type"] == "unlock_event"]
        assert len(admin_unlocks) == 1
        assert admin_unlocks[0]["username"] == "bob"

        # Now Alice unlocks: Alice receives her own unlock_event
        app.state.lock_state.mark_locked()  # the relock timer is off in tests
        assert client.post("/api/lock/unlock", headers=alice_headers).status_code == 200
        a_status = ws_alice.receive_json()
        a_event = ws_alice.receive_json()
        assert a_status["type"] == "device_status"
        assert a_event["type"] == "unlock_event"
        assert a_event["username"] == "alice"


def test_ws_events_never_send_match_or_unsure_lines(api_client):
    client, _SessionMaker, app = api_client
    _bob, _bob_headers, bob_token = _register_and_login(client, "bob", [1], role="user")

    with client.websocket_connect(f"/ws/events?token={bob_token}") as ws_bob:
        app.state.mqtt_bridge.handle_incoming_message("wand/events", "MATCH 4")
        app.state.mqtt_bridge.handle_incoming_message("wand/events", "UNSURE")
        app.state.mqtt_bridge.handle_incoming_message("wand/status", "online")  # marker
        assert ws_bob.receive_json()["type"] == "device_status"


def test_logout_and_account_deletion_close_open_websockets(api_client):
    client, _SessionMaker, _app = api_client

    # Logout closes socket for that token
    _alice, alice_headers, alice_token = _register_and_login(client, "alice", [0], role="user")
    with client.websocket_connect(f"/ws/events?token={alice_token}") as ws:
        assert client.post("/api/auth/logout", headers=alice_headers).status_code == 200
        with pytest.raises(WebSocketDisconnect) as exc_info:
            ws.receive_json()
        assert exc_info.value.code == 1008

    # Self account deletion closes open socket
    _bob, bob_headers, bob_token = _register_and_login(client, "bob", [1], role="user")
    with client.websocket_connect(f"/ws/events?token={bob_token}") as ws:
        assert client.delete("/api/users/me", headers=bob_headers).status_code == 200
        with pytest.raises(WebSocketDisconnect) as exc_info:
            ws.receive_json()
        assert exc_info.value.code == 1008
