import os
import time

from fastapi.testclient import TestClient
import pytest
from sqlalchemy.orm import sessionmaker
from starlette.websockets import WebSocketDisconnect

from app.config import Settings
from app.database import Base, create_db_engine, get_db, init_db
from app.main import create_app
from tests.helpers import FakeMqttClient, force_role


def _make_client(ttl_seconds: float = 300.0):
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
        enrolment_ttl_seconds=ttl_seconds,
    )
    app = create_app(settings_override=settings, session_factory=TestingSessionLocal)
    app.state.mqtt_bridge._client = FakeMqttClient()  # enrolling tells the lock, so it needs a broker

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


def _reserve(client: TestClient, headers):
    """Reserve the wand the only way left: by opening an enrolment."""
    return client.post("/api/enrolment", headers=headers)


def test_reserving_and_releasing_the_wand_require_a_signed_in_session():
    app, engine = _make_client()
    try:
        with TestClient(app) as client:
            assert client.post("/api/enrolment").status_code == 401
            assert client.delete("/api/gesture-capture/some-token").status_code == 401
    finally:
        Base.metadata.drop_all(bind=engine)
        engine.dispose()


def test_only_enrolment_hands_out_the_wand():
    """The PIN input screen's plain reservation and its gesture socket went with the PIN (#69)."""
    app, engine = _make_client()
    try:
        paths = app.openapi()["paths"]
        assert "/api/gesture-capture" not in paths
        assert set(paths["/api/gesture-capture/{capture_token}"]) == {"delete"}

        with TestClient(app) as client:
            headers, _token = _register_and_login(client, "alice", "alicepass1")
            assert client.post("/api/gesture-capture", headers=headers).status_code == 404
            # No route: the socket is refused before it opens, unlike /ws/events, which accepts then closes
            with pytest.raises(WebSocketDisconnect):
                with client.websocket_connect("/ws/gestures?capture=anything"):
                    pass
    finally:
        Base.metadata.drop_all(bind=engine)
        engine.dispose()


def test_second_reservation_while_live_returns_409_wand_busy_and_stop_releases():
    app, engine = _make_client()
    try:
        with TestClient(app) as client:
            headers, _token = _register_and_login(client, "alice", "alicepass1", role="user")

            first = _reserve(client, headers)
            assert first.status_code == 201
            token1 = first.json()["capture_token"]

            second = _reserve(client, headers)
            assert second.status_code == 409
            assert second.json()["detail"] == "wand busy"

            # A wrong token releases nothing
            assert client.delete("/api/gesture-capture/not-the-token", headers=headers).status_code == 200
            assert _reserve(client, headers).status_code == 409

            stop_res = client.delete(f"/api/gesture-capture/{token1}", headers=headers)
            assert stop_res.status_code == 200

            assert _reserve(client, headers).status_code == 201
    finally:
        Base.metadata.drop_all(bind=engine)
        engine.dispose()


def test_expired_reservation_allows_a_new_one():
    app, engine = _make_client(ttl_seconds=0.15)
    try:
        with TestClient(app) as client:
            headers, _token = _register_and_login(client, "alice", "alicepass1", role="user")
            assert _reserve(client, headers).status_code == 201
            assert _reserve(client, headers).status_code == 409

            time.sleep(0.25)

            assert _reserve(client, headers).status_code == 201
    finally:
        Base.metadata.drop_all(bind=engine)
        engine.dispose()


def test_logout_and_account_deletion_release_the_wand():
    app, engine = _make_client()
    try:
        with TestClient(app) as client:
            alice_headers, _alice_token = _register_and_login(client, "alice", "alicepass1", role="user")
            bob_headers, _bob_token = _register_and_login(client, "bob", "bobpass123", role="user")
            carol_headers, _carol_token = _register_and_login(client, "carol", "carolpass1", role="user")

            # While Alice holds the wand, Bob gets 409 wand busy
            assert _reserve(client, alice_headers).status_code == 201
            assert _reserve(client, bob_headers).status_code == 409

            # Alice logs out -> her reservation is released, so Bob gets the wand without waiting for TTL
            assert client.post("/api/auth/logout", headers=alice_headers).status_code == 200
            assert _reserve(client, bob_headers).status_code == 201
            assert _reserve(client, carol_headers).status_code == 409

            # Bob deletes his account -> Carol can reserve immediately
            assert client.delete("/api/users/me", headers=bob_headers).status_code == 200
            assert _reserve(client, carol_headers).status_code == 201
    finally:
        Base.metadata.drop_all(bind=engine)
        engine.dispose()
