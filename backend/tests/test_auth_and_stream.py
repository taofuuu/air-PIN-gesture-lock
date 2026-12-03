from datetime import datetime, timedelta, timezone
import os
import uuid

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from app.config import Settings
from app.database import Base, create_db_engine, get_db, init_db
from app.main import create_app
from app.models import User, UserSession
from app.services.mqtt_bridge import parse_device_status, parse_wand_event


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


def test_first_account_is_admin_and_later_registrations_cannot_pick_a_role(api_client):
    client, SessionMaker, _app = api_client

    res = client.post(
        "/api/auth/register",
        json={"username": "alice", "password": "MySecretPassword123"},
    )
    assert res.status_code == 201
    body = res.json()
    assert body["username"] == "alice"
    # First account in an empty database, so the install has one admin
    assert body["role"] == "admin"
    assert "password_hash" not in body
    assert "password" not in body

    # A later registration stays a user even when it asks for admin.
    # Long passwords (>72 bytes) also work safely via SHA-256 pre-hashing
    res_admin = client.post(
        "/api/auth/register",
        json={"username": "admin_bob", "password": "A" * 100, "role": "admin"},
    )
    assert res_admin.status_code == 201
    assert res_admin.json()["role"] == "user"

    with SessionMaker() as db:
        stored = db.scalar(select(User).where(User.username == "alice"))
        assert stored is not None
        assert stored.password_hash.startswith("$2b$")
        assert "MySecretPassword123" not in stored.password_hash


def test_register_duplicate_username_returns_409(api_client):
    client, _SessionMaker, _app = api_client

    first = client.post(
        "/api/auth/register",
        json={"username": "alice", "password": "password123"},
    )
    assert first.status_code == 201

    dup = client.post(
        "/api/auth/register",
        json={"username": "alice", "password": "otherpassword123"},
    )
    assert dup.status_code == 409


@pytest.mark.parametrize("bad_password", ["", "1234567", "short", "        "])
def test_register_rejects_passwords_shorter_than_8_chars_or_blank(api_client, bad_password):
    client, _SessionMaker, _app = api_client
    res = client.post(
        "/api/auth/register",
        json={"username": "charlie", "password": bad_password},
    )
    assert res.status_code == 422


def test_login_and_wrong_password_returns_401(api_client):
    client, _SessionMaker, _app = api_client

    client.post(
        "/api/auth/register",
        json={"username": "alice", "password": "correcthorse123"},
    )

    bad_pw = client.post(
        "/api/auth/login",
        json={"username": "alice", "password": "wrongpassword123"},
    )
    assert bad_pw.status_code == 401

    unknown_user = client.post(
        "/api/auth/login",
        json={"username": "nobody", "password": "correcthorse123"},
    )
    assert unknown_user.status_code == 401

    ok = client.post(
        "/api/auth/login",
        json={"username": "alice", "password": "correcthorse123"},
    )
    assert ok.status_code == 200
    data = ok.json()
    assert data["token_type"] == "bearer"
    uuid.UUID(data["token_id"])
    assert data["user"]["username"] == "alice"
    assert "password_hash" not in data["user"]


def _login_status(client: TestClient, password: str, username: str = "alice") -> int:
    return client.post(
        "/api/auth/login", json={"username": username, "password": password}
    ).status_code


def test_sixth_sign_in_try_is_refused_even_with_the_right_account_password_for_15_minutes(
    api_client, monkeypatch
):
    client, _SessionMaker, _app = api_client
    now = [1000.0]
    monkeypatch.setattr("app.services.login_guard.monotonic", lambda: now[0])
    client.post("/api/auth/register", json={"username": "alice", "password": "correcthorse123"})

    for _ in range(5):
        assert _login_status(client, "wrongpassword123") == 401
    assert _login_status(client, "correcthorse123") == 429

    now[0] += 15 * 60 - 1
    assert _login_status(client, "correcthorse123") == 429
    now[0] += 1
    assert _login_status(client, "correcthorse123") == 200


def test_a_correct_sign_in_resets_the_wrong_account_password_count(api_client):
    client, _SessionMaker, _app = api_client
    client.post("/api/auth/register", json={"username": "alice", "password": "correcthorse123"})

    for _ in range(2):
        for _ in range(4):
            assert _login_status(client, "wrongpassword123") == 401
        assert _login_status(client, "correcthorse123") == 200


def test_logout_revokes_token_immediately_and_blocks_reuse(api_client):
    client, SessionMaker, _app = api_client

    client.post(
        "/api/auth/register",
        json={"username": "alice", "password": "password123"},
    )
    login_res = client.post(
        "/api/auth/login",
        json={"username": "alice", "password": "password123"},
    )
    token_id = login_res.json()["token_id"]
    headers = {"Authorization": f"Bearer {token_id}"}

    session_res = client.get("/api/auth/session", headers=headers)
    assert session_res.status_code == 200
    assert session_res.json()["user"]["username"] == "alice"

    logout_res = client.post("/api/auth/logout", headers=headers)
    assert logout_res.status_code == 200

    with SessionMaker() as db:
        row = db.get(UserSession, uuid.UUID(token_id))
        assert row is not None
        assert row.revoked_at is not None

    assert client.get("/api/auth/session", headers=headers).status_code == 401
    assert client.post("/api/auth/logout", headers=headers).status_code == 401


def test_expired_token_returns_401(api_client):
    client, SessionMaker, _app = api_client

    client.post(
        "/api/auth/register",
        json={"username": "dave", "password": "password123"},
    )
    login_res = client.post(
        "/api/auth/login",
        json={"username": "dave", "password": "password123"},
    )
    token_id = login_res.json()["token_id"]

    with SessionMaker() as db:
        row = db.get(UserSession, uuid.UUID(token_id))
        row.expires_at = datetime.now(timezone.utc) - timedelta(minutes=1)
        db.commit()

    res = client.get("/api/auth/session", headers={"Authorization": f"Bearer {token_id}"})
    assert res.status_code == 401


def test_mqtt_gesture_events_stream_to_capture_socket_only(api_client):
    client, _SessionMaker, app = api_client

    client.post(
        "/api/auth/register",
        json={"username": "stream_user", "password": "password123"},
    )
    token_id = client.post(
        "/api/auth/login",
        json={"username": "stream_user", "password": "password123"},
    ).json()["token_id"]
    headers = {"Authorization": f"Bearer {token_id}"}

    cap = client.post("/api/gesture-capture", headers=headers)
    assert cap.status_code == 201
    capture_token = cap.json()["capture_token"]

    with (
        client.websocket_connect(f"/ws/events?token={token_id}") as ws_events,
        client.websocket_connect(f"/ws/gestures?capture={capture_token}") as ws_gestures,
    ):
        app.state.mqtt_bridge.handle_incoming_message("wand/events", "GESTURE 7")
        msg_valid = ws_gestures.receive_json()
        assert msg_valid["type"] == "gesture"
        assert msg_valid["gesture_id"] == 7
        assert msg_valid["unsure"] is False

        app.state.mqtt_bridge.handle_incoming_message("wand/events", "GESTURE -1")
        msg_unsure = ws_gestures.receive_json()
        assert msg_unsure["type"] == "gesture"
        assert msg_unsure["gesture_id"] == -1
        assert msg_unsure["unsure"] is True

        app.state.mqtt_bridge.handle_incoming_message("wand/status", "online")
        msg_status = ws_events.receive_json()
        assert msg_status["type"] == "device_status"
        assert msg_status["device_online"] is True


def test_wand_event_parsers_handle_all_protocol_messages():
    assert parse_wand_event("GESTURE 0")["gesture_id"] == 0
    assert parse_wand_event("GESTURE -1")["unsure"] is True
    assert parse_wand_event("UNLOCK OK")["event_type"] == "UNLOCK_OK"
    assert parse_wand_event("UNLOCK FAIL")["event_type"] == "UNLOCK_FAIL"
    assert parse_wand_event("GARBAGE") is None
    assert parse_wand_event("GESTURE abc") is None
    assert parse_device_status("online")["device_online"] is True
    assert parse_device_status("offline")["device_online"] is False
    assert parse_device_status("unknown") is None
