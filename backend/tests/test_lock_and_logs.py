import os
from unittest.mock import MagicMock

from fastapi.testclient import TestClient
import pytest
from sqlalchemy.orm import sessionmaker

from app.config import Settings
from app.database import Base, create_db_engine, get_db, init_db
from app.main import create_app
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


def test_lock_endpoints_require_authentication(api_client):
    client, _SessionMaker, _app = api_client

    assert client.get("/api/lock/status").status_code == 401
    assert client.post("/api/lock/unlock").status_code == 401
    assert client.get("/api/lock/logs").status_code == 401

    _user, headers, _token = _register_and_login(client, "alice", [1], role="user")
    assert client.post("/api/auth/logout", headers=headers).status_code == 200

    assert client.get("/api/lock/status", headers=headers).status_code == 401
    assert client.post("/api/lock/unlock", headers=headers).status_code == 401
    assert client.get("/api/lock/logs", headers=headers).status_code == 401


def test_both_user_and_admin_can_remote_unlock_and_publish_open(api_client, monkeypatch):
    client, _SessionMaker, app = api_client
    _alice, alice_headers, alice_token = _register_and_login(client, "alice", [0, 1], role="user")
    _admin, admin_headers, _admin_token = _register_and_login(client, "boss", [2, 3], role="admin")

    published_cmds: list[str] = []

    def _fake_publish(cmd: str) -> bool:
        published_cmds.append(cmd)
        return True

    monkeypatch.setattr(app.state.mqtt_bridge, "publish_command", _fake_publish)

    with client.websocket_connect(f"/ws/events?token={alice_token}") as ws:
        res_user = client.post("/api/lock/unlock", headers=alice_headers)
        assert res_user.status_code == 200
        body = res_user.json()
        assert body["command_published"] is True
        assert body["door_state"] == "unlocked"
        assert body["log"]["event_type"] == "REMOTE_OPEN"
        assert body["log"]["source"] == "WEB"
        assert body["log"]["username"] == "alice"

        msg_status = ws.receive_json()
        msg_event = ws.receive_json()
        assert msg_status["type"] == "device_status"
        assert msg_status["door_state"] == "unlocked"
        assert msg_event["type"] == "unlock_event"
        assert msg_event["event_type"] == "REMOTE_OPEN"
        assert msg_event["username"] == "alice"

    app.state.lock_state.mark_locked()  # stands in for the relock timer, which the tests switch off
    res_admin = client.post("/api/lock/unlock", headers=admin_headers)
    assert res_admin.status_code == 200
    assert published_cmds == ["OPEN", "OPEN"]


def test_remote_unlock_returns_503_and_keeps_door_locked_when_broker_unreachable(api_client, monkeypatch):
    client, _SessionMaker, app = api_client
    _alice, alice_headers, alice_token = _register_and_login(client, "alice", [0, 1], role="user")

    monkeypatch.setattr(app.state.mqtt_bridge, "publish_command", lambda _cmd: False)

    with client.websocket_connect(f"/ws/events?token={alice_token}") as ws:
        res = client.post("/api/lock/unlock", headers=alice_headers)
        assert res.status_code == 503

        # Only the failed unlock_event log row is broadcast (not an unlocked device_status)
        msg = ws.receive_json()
        assert msg["type"] == "unlock_event"
        assert msg["event_type"] == "REMOTE_OPEN"
        assert msg["success"] is False
        assert msg["username"] == "alice"

    status_res = client.get("/api/lock/status", headers=alice_headers)
    assert status_res.status_code == 200
    assert status_res.json()["door_state"] == "locked"

    logs = client.get("/api/lock/logs", headers=alice_headers).json()
    assert len(logs) == 1
    assert logs[0]["event_type"] == "REMOTE_OPEN"
    assert logs[0]["success"] is False


def test_remote_unlock_is_refused_while_the_lock_is_open_or_cooling_down(api_client, monkeypatch):
    client, _SessionMaker, app = api_client
    _alice, headers, _token = _register_and_login(client, "alice", [0, 1], role="user")
    published_cmds: list[str] = []
    monkeypatch.setattr(app.state.mqtt_bridge, "publish_command", lambda cmd: published_cmds.append(cmd) or True)

    assert client.post("/api/lock/unlock", headers=headers).status_code == 200

    refused = client.post("/api/lock/unlock", headers=headers)
    assert refused.status_code == 409
    assert "already open" in refused.json()["detail"]
    assert published_cmds == ["OPEN"]  # the second OPEN never reached the lock
    assert len(client.get("/api/lock/logs", headers=headers).json()) == 1  # and left no log row

    app.state.lock_state.mark_locked()  # the relock timer firing
    assert client.post("/api/lock/unlock", headers=headers).status_code == 200
    assert published_cmds == ["OPEN", "OPEN"]


def test_a_wand_unlock_also_blocks_a_remote_unlock(api_client, monkeypatch):
    client, _SessionMaker, app = api_client
    _alice, headers, _token = _register_and_login(client, "alice", [0, 1], role="user")
    published_cmds: list[str] = []
    monkeypatch.setattr(app.state.mqtt_bridge, "publish_command", lambda cmd: published_cmds.append(cmd) or True)

    app.state.mqtt_bridge.handle_incoming_message("wand/events", "UNLOCK OK")

    assert client.post("/api/lock/unlock", headers=headers).status_code == 409
    assert published_cmds == []


def test_publish_command_refuses_while_mqtt_disconnected(api_client):
    _client, _SessionMaker, app = api_client
    bridge = app.state.mqtt_bridge

    # No client at all
    assert bridge.publish_command("OPEN") is False

    # Disconnected paho client: must NOT call client.publish() so QoS 1 never queues for later
    fake_client = MagicMock()
    fake_client.is_connected.return_value = False
    bridge._client = fake_client

    assert bridge.publish_command("OPEN") is False
    fake_client.publish.assert_not_called()


def test_mqtt_hardware_status_and_unlock_events_persist_and_broadcast(api_client):
    client, _SessionMaker, app = api_client
    _admin, admin_headers, admin_token = _register_and_login(client, "boss", [1, 2], role="admin")

    initial = client.get("/api/lock/status", headers=admin_headers)
    assert initial.status_code == 200
    assert initial.json()["device_online"] is False
    assert initial.json()["door_state"] == "locked"

    with client.websocket_connect(f"/ws/events?token={admin_token}") as ws:
        app.state.mqtt_bridge.handle_incoming_message("wand/status", "online")
        ws_online = ws.receive_json()
        assert ws_online["type"] == "device_status"
        assert ws_online["device_online"] is True
        assert ws_online["door_state"] == "locked"

        app.state.mqtt_bridge.handle_incoming_message("wand/events", "UNLOCK FAIL")
        ws_fail = ws.receive_json()
        assert ws_fail["type"] == "unlock_event"
        assert ws_fail["event_type"] == "UNLOCK_FAIL"
        assert ws_fail["success"] is False
        assert isinstance(ws_fail["id"], int)

        app.state.mqtt_bridge.handle_incoming_message("wand/events", "UNLOCK OK")
        received = [ws.receive_json(), ws.receive_json()]
        by_type = {m["type"]: m for m in received}
        assert by_type["device_status"]["door_state"] == "unlocked"
        assert by_type["unlock_event"]["event_type"] == "UNLOCK_OK"
        assert by_type["unlock_event"]["success"] is True

    after = client.get("/api/lock/status", headers=admin_headers)
    assert after.json()["device_online"] is True
    assert after.json()["door_state"] == "unlocked"

    logs = client.get("/api/lock/logs", headers=admin_headers).json()
    assert [entry["event_type"] for entry in logs] == ["UNLOCK_OK", "UNLOCK_FAIL"]
    assert all(entry["source"] == "HARDWARE" for entry in logs)


def test_logs_are_filtered_by_role(api_client, monkeypatch):
    client, _SessionMaker, app = api_client
    monkeypatch.setattr(app.state.mqtt_bridge, "publish_command", lambda _cmd: True)

    _alice, alice_headers, _t1 = _register_and_login(client, "alice", [0], role="user")
    _bob, bob_headers, _t2 = _register_and_login(client, "bob", [1], role="user")
    _admin, admin_headers, _t3 = _register_and_login(client, "boss", [2], role="admin")

    assert client.post("/api/lock/unlock", headers=alice_headers).status_code == 200
    app.state.lock_state.mark_locked()
    assert client.post("/api/lock/unlock", headers=bob_headers).status_code == 200
    app.state.mqtt_bridge.handle_incoming_message("wand/events", "UNLOCK OK")

    alice_logs = client.get("/api/lock/logs", headers=alice_headers).json()
    assert len(alice_logs) == 1
    assert alice_logs[0]["username"] == "alice"

    bob_logs = client.get("/api/lock/logs", headers=bob_headers).json()
    assert len(bob_logs) == 1
    assert bob_logs[0]["username"] == "bob"

    admin_logs = client.get("/api/lock/logs", headers=admin_headers).json()
    assert len(admin_logs) == 3
    assert {row["event_type"] for row in admin_logs} == {"REMOTE_OPEN", "UNLOCK_OK"}
