import os
import uuid

from fastapi.testclient import TestClient
from pydantic import ValidationError
import pytest
from sqlalchemy.orm import sessionmaker
from starlette.websockets import WebSocketDisconnect

from app.config import Settings
from app.database import Base, create_db_engine, get_db, init_db
from app.main import create_app
from app.models import User, UserLockPin
from app.schemas.users import UserDetail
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


def _register_and_login(client: TestClient, username: str, password: str, role: str = "user"):
    reg = client.post(
        "/api/auth/register",
        json={"username": username, "password": password},
    )
    assert reg.status_code == 201, reg.text
    body = reg.json()
    if body["role"] != role:
        force_role(client, username, role)
        body["role"] = role
    login = client.post(
        "/api/auth/login",
        json={"username": username, "password": password},
    )
    assert login.status_code == 200, login.text
    token = login.json()["token_id"]
    return body, {"Authorization": f"Bearer {token}"}


def test_get_and_update_own_profile_requires_current_password(api_client):
    client, _SessionMaker, _app = api_client
    _alice, headers = _register_and_login(client, "alice", "alicepass1", role="user")
    _register_and_login(client, "bob", "bobpass123", role="user")

    me = client.get("/api/users/me", headers=headers)
    assert me.status_code == 200
    assert me.json()["username"] == "alice"
    assert me.json()["has_wand_pin"] is False
    assert "password" not in me.json()
    assert "password_hash" not in me.json()

    # Missing current_password -> 422
    assert client.patch("/api/users/me", headers=headers, json={"new_username": "alice2"}).status_code == 422

    # Wrong current_password -> 403
    assert (
        client.patch(
            "/api/users/me",
            headers=headers,
            json={"current_password": "wrongpassword", "new_username": "alice2"},
        ).status_code
        == 403
    )

    # New password shorter than 8 chars -> 422
    assert (
        client.patch(
            "/api/users/me",
            headers=headers,
            json={"current_password": "alicepass1", "new_password": "short"},
        ).status_code
        == 422
    )

    # Duplicate username -> 409
    assert (
        client.patch(
            "/api/users/me",
            headers=headers,
            json={"current_password": "alicepass1", "new_username": "bob"},
        ).status_code
        == 409
    )

    # Valid username + account password change
    updated = client.patch(
        "/api/users/me",
        headers=headers,
        json={
            "current_password": "alicepass1",
            "new_username": "alice_new",
            "new_password": "newalicepass99",
        },
    )
    assert updated.status_code == 200
    assert updated.json()["username"] == "alice_new"
    assert "password_hash" not in updated.json()

    # Old password rejected, new password succeeds
    assert (
        client.post("/api/auth/login", json={"username": "alice_new", "password": "alicepass1"}).status_code
        == 401
    )
    assert (
        client.post(
            "/api/auth/login", json={"username": "alice_new", "password": "newalicepass99"}
        ).status_code
        == 200
    )


def test_wrong_current_account_passwords_on_profile_change_count_towards_the_sign_in_lockout(api_client):
    client, _SessionMaker, _app = api_client
    _alice, headers = _register_and_login(client, "alice", "alicepass1")

    def login(password: str) -> int:
        return client.post(
            "/api/auth/login", json={"username": "alice", "password": password}
        ).status_code

    def rename(current_password: str) -> int:
        return client.patch(
            "/api/users/me",
            headers=headers,
            json={"current_password": current_password, "new_username": "alice2"},
        ).status_code

    for _ in range(3):
        assert login("wrongpassword") == 401
    for _ in range(2):
        assert rename("wrongpassword") == 403

    assert login("alicepass1") == 429
    assert rename("alicepass1") == 429
    assert (
        client.put(
            "/api/users/me/wand-pin",
            headers=headers,
            json={"current_password": "alicepass1", "gesture_sequence": [0, 2, 1]},
        ).status_code
        == 429
    )


def test_user_can_record_update_and_delete_own_wand_gesture_pin(api_client):
    client, SessionMaker, _app = api_client
    alice, headers = _register_and_login(client, "alice", "alicepass1", role="user")

    # Initially not configured
    initial = client.get("/api/users/me/wand-pin", headers=headers)
    assert initial.status_code == 200
    assert initial.json()["configured"] is False

    # Rejects wrong account password (403)
    bad_pw = client.put(
        "/api/users/me/wand-pin",
        headers=headers,
        json={"current_password": "wrongpassword", "gesture_sequence": [0, 2, 1]},
    )
    assert bad_pw.status_code == 403

    # Rejects empty or unsure (-1) gesture sequences (422)
    assert (
        client.put(
            "/api/users/me/wand-pin",
            headers=headers,
            json={"current_password": "alicepass1", "gesture_sequence": []},
        ).status_code
        == 422
    )
    assert (
        client.put(
            "/api/users/me/wand-pin",
            headers=headers,
            json={"current_password": "alicepass1", "gesture_sequence": [0, -1, 2]},
        ).status_code
        == 422
    )

    # Save valid wand gesture PIN
    saved = client.put(
        "/api/users/me/wand-pin",
        headers=headers,
        json={"current_password": "alicepass1", "gesture_sequence": [0, 2, 1, 3]},
    )
    assert saved.status_code == 200
    body = saved.json()
    assert body["configured"] is True
    assert body["gesture_count"] == 4
    assert "pin_hash" not in body
    assert "gesture_sequence" not in body

    # Stored as bcrypt hash in user_lock_pins table
    with SessionMaker() as db:
        pin_row = db.get(UserLockPin, uuid.UUID(alice["id"]))
        assert pin_row is not None
        assert pin_row.pin_hash.startswith("$2b$")
        assert "0,2,1,3" not in pin_row.pin_hash

    # Profile reflects wand PIN status without exposing hash
    me = client.get("/api/users/me", headers=headers).json()
    assert me["has_wand_pin"] is True
    assert me["wand_pin_length"] == 4

    # Login response includes accurate wand PIN detail without a second request
    relogin = client.post("/api/auth/login", json={"username": "alice", "password": "alicepass1"})
    assert relogin.status_code == 200
    assert relogin.json()["user"]["has_wand_pin"] is True
    assert relogin.json()["user"]["wand_pin_length"] == 4

    # Updating replaces sequence length
    updated = client.put(
        "/api/users/me/wand-pin",
        headers=headers,
        json={"current_password": "alicepass1", "gesture_sequence": [1, 1]},
    )
    assert updated.status_code == 200
    assert updated.json()["gesture_count"] == 2

    # Deleting wand PIN requires current_password
    assert client.delete("/api/users/me/wand-pin", headers=headers).status_code == 422
    assert (
        client.request(
            "DELETE",
            "/api/users/me/wand-pin",
            headers=headers,
            json={"current_password": "wrongpassword"},
        ).status_code
        == 403
    )

    # Deleting wand PIN with correct password clears it
    deleted = client.request(
        "DELETE",
        "/api/users/me/wand-pin",
        headers=headers,
        json={"current_password": "alicepass1"},
    )
    assert deleted.status_code == 200
    assert deleted.json()["configured"] is False


def test_delete_own_account_cascades_sessions_and_wand_pin(api_client):
    client, SessionMaker, _app = api_client
    alice, headers = _register_and_login(client, "alice", "alicepass1", role="user")

    assert (
        client.put(
            "/api/users/me/wand-pin",
            headers=headers,
            json={"current_password": "alicepass1", "gesture_sequence": [2, 3]},
        ).status_code
        == 200
    )

    res = client.delete("/api/users/me", headers=headers)
    assert res.status_code == 200
    assert res.json()["deleted_user_id"] == alice["id"]

    # Token revoked immediately and wand PIN cascaded
    assert client.get("/api/users/me", headers=headers).status_code == 401
    with SessionMaker() as db:
        assert db.get(UserLockPin, uuid.UUID(alice["id"])) is None


def test_admin_can_list_all_users_without_passwords_and_regular_user_is_forbidden(api_client):
    client, _SessionMaker, _app = api_client
    _alice, user_headers = _register_and_login(client, "alice", "alicepass1", role="user")
    _admin, admin_headers = _register_and_login(client, "boss", "bosspass12", role="admin")

    assert client.get("/api/admin/users", headers=user_headers).status_code == 403

    res = client.get("/api/admin/users", headers=admin_headers)
    assert res.status_code == 200
    users = res.json()
    assert {u["username"] for u in users} == {"alice", "boss"}
    for u in users:
        assert "password" not in u
        assert "password_hash" not in u
        assert "pin_hash" not in u


def test_admin_can_delete_regular_user_other_admin_and_self(api_client):
    client, _SessionMaker, _app = api_client
    alice, user_headers = _register_and_login(client, "alice", "alicepass1", role="user")
    admin1, admin1_headers = _register_and_login(client, "admin1", "adminpass1", role="admin")
    admin2, admin2_headers = _register_and_login(client, "admin2", "adminpass2", role="admin")
    admin3, admin3_headers = _register_and_login(client, "admin3", "adminpass3", role="admin")

    assert client.delete(f"/api/admin/users/{admin2['id']}", headers=user_headers).status_code == 403
    assert client.delete(f"/api/admin/users/{uuid.uuid4()}", headers=admin1_headers).status_code == 404

    assert client.delete(f"/api/admin/users/{alice['id']}", headers=admin1_headers).status_code == 200
    assert client.get("/api/users/me", headers=user_headers).status_code == 401

    assert client.delete(f"/api/admin/users/{admin3['id']}", headers=admin1_headers).status_code == 200
    assert client.get("/api/users/me", headers=admin3_headers).status_code == 401

    # Deleting itself is allowed because admin2 is left behind
    assert client.delete(f"/api/admin/users/{admin1['id']}", headers=admin1_headers).status_code == 200
    assert client.get("/api/users/me", headers=admin1_headers).status_code == 401
    assert client.get("/api/users/me", headers=admin2_headers).status_code == 200


def test_admin_can_change_another_users_role_and_regular_user_is_forbidden(api_client):
    client, _SessionMaker, _app = api_client
    alice, user_headers = _register_and_login(client, "alice", "alicepass1", role="user")
    _boss, admin_headers = _register_and_login(client, "boss", "bosspass12", role="admin")
    alice_token = user_headers["Authorization"].split()[1]

    assert client.get("/api/admin/users", headers=user_headers).status_code == 403
    role_url = f"/api/admin/users/{alice['id']}"
    # The role it already has changes nothing
    assert client.patch(role_url, headers=admin_headers, json={"role": "user"}).json()["role"] == "user"
    assert client.patch(role_url, headers=user_headers, json={"role": "admin"}).status_code == 403
    assert client.patch(role_url, headers=admin_headers, json={"role": "root"}).status_code == 422
    assert (
        client.patch(
            f"/api/admin/users/{uuid.uuid4()}", headers=admin_headers, json={"role": "admin"}
        ).status_code
        == 404
    )

    promoted = client.patch(role_url, headers=admin_headers, json={"role": "admin"})
    assert promoted.status_code == 200, promoted.text
    assert promoted.json()["role"] == "admin"
    assert client.get("/api/admin/users", headers=user_headers).status_code == 200

    # A role change closes that user's event sockets, which carry the old role's scope
    with client.websocket_connect(f"/ws/events?token={alice_token}") as ws_alice:
        demoted = client.patch(role_url, headers=admin_headers, json={"role": "user"})
        assert demoted.status_code == 200
        assert demoted.json()["role"] == "user"
        with pytest.raises(WebSocketDisconnect) as exc_info:
            ws_alice.receive_json()
        assert exc_info.value.code == 1001

    # The token outlives the close, so the dashboard reconnects under the new role
    with client.websocket_connect(f"/ws/events?token={alice_token}") as ws_reconnected:
        _app.state.mqtt_bridge.handle_incoming_message("wand/status", "online")
        assert ws_reconnected.receive_json()["type"] == "device_status"

    # The session stays valid, but it is no longer an admin's
    assert client.get("/api/users/me", headers=user_headers).status_code == 200
    assert client.get("/api/admin/users", headers=user_headers).status_code == 403


def test_last_admin_cannot_be_demoted_or_deleted(api_client):
    client, _SessionMaker, _app = api_client
    _alice, _user_headers = _register_and_login(client, "alice", "alicepass1", role="user")
    boss, admin_headers = _register_and_login(client, "boss", "bosspass12", role="admin")
    boss_url = f"/api/admin/users/{boss['id']}"

    assert client.patch(boss_url, headers=admin_headers, json={"role": "user"}).status_code == 409
    assert client.delete(boss_url, headers=admin_headers).status_code == 409
    assert client.delete("/api/users/me", headers=admin_headers).status_code == 409

    # Still the admin, and still the only one
    assert client.get("/api/admin/users", headers=admin_headers).status_code == 200

    # A second admin makes demoting the first one allowed
    second, second_headers = _register_and_login(client, "boss2", "bosspass13", role="admin")
    assert client.patch(boss_url, headers=second_headers, json={"role": "user"}).status_code == 200
    assert client.patch(
        f"/api/admin/users/{second['id']}", headers=second_headers, json={"role": "user"}
    ).status_code == 409


def test_changing_password_revokes_other_sessions_and_closes_their_websockets(api_client):
    client, _SessionMaker, _app = api_client
    _alice, headers_a = _register_and_login(client, "alice", "alicepass1", role="user")

    login_b = client.post("/api/auth/login", json={"username": "alice", "password": "alicepass1"})
    assert login_b.status_code == 200
    token_b = login_b.json()["token_id"]
    headers_b = {"Authorization": f"Bearer {token_b}"}

    # Session B holds both an events WebSocket and an active gesture capture
    cap_b = client.post("/api/gesture-capture", headers=headers_b)
    assert cap_b.status_code == 201

    with client.websocket_connect(f"/ws/events?token={token_b}") as ws_b:
        # Session A changes password
        res = client.patch(
            "/api/users/me",
            headers=headers_a,
            json={"current_password": "alicepass1", "new_password": "newalicepass99"},
        )
        assert res.status_code == 200

        # Session B's WebSocket is closed with 1008
        with pytest.raises(WebSocketDisconnect) as exc_info:
            ws_b.receive_json()
        assert exc_info.value.code == 1008

    # Session A remains valid; Session B is revoked; Session B's capture was released
    assert client.get("/api/users/me", headers=headers_a).status_code == 200
    assert client.get("/api/users/me", headers=headers_b).status_code == 401
    assert client.post("/api/gesture-capture", headers=headers_a).status_code == 201


def test_user_detail_requires_explicit_wand_pin_fields(api_client):
    client, SessionMaker, _app = api_client
    alice, _headers = _register_and_login(client, "alice", "alicepass1", role="user")

    with SessionMaker() as db:
        user_row = db.get(User, uuid.UUID(alice["id"]))
        assert user_row is not None
        with pytest.raises(ValidationError):
            UserDetail.model_validate(user_row)
