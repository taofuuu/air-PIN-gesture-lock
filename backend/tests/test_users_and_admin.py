import os
import uuid

from fastapi.testclient import TestClient
import pytest
from sqlalchemy.orm import sessionmaker

from app.config import Settings
from app.database import Base, create_db_engine, get_db, init_db
from app.main import create_app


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
        json={"username": username, "gesture_sequence": seq, "role": role},
    )
    assert reg.status_code == 201, reg.text
    login = client.post(
        "/api/auth/login",
        json={"username": username, "gesture_sequence": seq},
    )
    assert login.status_code == 200, login.text
    token = login.json()["token_id"]
    return reg.json(), {"Authorization": f"Bearer {token}"}


def test_get_and_update_own_profile_requires_current_gesture_password(api_client):
    client, _SessionMaker, _app = api_client
    _alice, headers = _register_and_login(client, "alice", [0, 1, 2], role="user")
    _register_and_login(client, "bob", [3, 2], role="user")

    me = client.get("/api/users/me", headers=headers)
    assert me.status_code == 200
    assert me.json()["username"] == "alice"
    assert "password" not in me.json()
    assert "password_hash" not in me.json()

    # Missing current_gesture_sequence -> 422
    missing_pw = client.patch("/api/users/me", headers=headers, json={"new_username": "alice2"})
    assert missing_pw.status_code == 422

    # Wrong current_gesture_sequence -> 403
    wrong_pw = client.patch(
        "/api/users/me",
        headers=headers,
        json={"current_gesture_sequence": [9, 9], "new_username": "alice2"},
    )
    assert wrong_pw.status_code == 403

    # Duplicate username -> 409
    dup_name = client.patch(
        "/api/users/me",
        headers=headers,
        json={"current_gesture_sequence": [0, 1, 2], "new_username": "bob"},
    )
    assert dup_name.status_code == 409

    # Valid username + gesture password change
    updated = client.patch(
        "/api/users/me",
        headers=headers,
        json={
            "current_gesture_sequence": [0, 1, 2],
            "new_username": "alice_new",
            "new_gesture_sequence": [4, 5],
        },
    )
    assert updated.status_code == 200
    assert updated.json()["username"] == "alice_new"
    assert "password_hash" not in updated.json()

    # Old gesture password no longer logs in; new gesture password works
    old_login = client.post(
        "/api/auth/login",
        json={"username": "alice_new", "gesture_sequence": [0, 1, 2]},
    )
    assert old_login.status_code == 401

    new_login = client.post(
        "/api/auth/login",
        json={"username": "alice_new", "gesture_sequence": [4, 5]},
    )
    assert new_login.status_code == 200


def test_delete_own_account_invalidates_session_immediately(api_client):
    client, _SessionMaker, _app = api_client
    alice, headers = _register_and_login(client, "alice", [1], role="user")

    res = client.delete("/api/users/me", headers=headers)
    assert res.status_code == 200
    assert res.json()["deleted_user_id"] == alice["id"]

    # Token must no longer work
    after = client.get("/api/users/me", headers=headers)
    assert after.status_code == 401


def test_admin_can_list_all_users_without_passwords_and_regular_user_is_forbidden(api_client):
    client, _SessionMaker, _app = api_client
    _alice, user_headers = _register_and_login(client, "alice", [0, 1], role="user")
    _admin, admin_headers = _register_and_login(client, "boss", [2, 3], role="admin")

    # Regular user blocked
    forbidden = client.get("/api/admin/users", headers=user_headers)
    assert forbidden.status_code == 403

    # Admin sees all users, zero password fields
    res = client.get("/api/admin/users", headers=admin_headers)
    assert res.status_code == 200
    users = res.json()
    assert {u["username"] for u in users} == {"alice", "boss"}
    for u in users:
        assert "password" not in u
        assert "password_hash" not in u


def test_admin_can_delete_regular_user_other_admin_and_self(api_client):
    client, _SessionMaker, _app = api_client
    alice, user_headers = _register_and_login(client, "alice", [0], role="user")
    admin1, admin1_headers = _register_and_login(client, "admin1", [1], role="admin")
    admin2, admin2_headers = _register_and_login(client, "admin2", [2], role="admin")

    # Regular user cannot delete anyone via admin API
    assert client.delete(f"/api/admin/users/{admin2['id']}", headers=user_headers).status_code == 403

    # Unknown UUID -> 404
    assert client.delete(f"/api/admin/users/{uuid.uuid4()}", headers=admin1_headers).status_code == 404

    # Admin deletes regular user
    del_user = client.delete(f"/api/admin/users/{alice['id']}", headers=admin1_headers)
    assert del_user.status_code == 200
    assert client.get("/api/users/me", headers=user_headers).status_code == 401

    # Admin deletes another admin
    del_admin2 = client.delete(f"/api/admin/users/{admin2['id']}", headers=admin1_headers)
    assert del_admin2.status_code == 200
    assert client.get("/api/users/me", headers=admin2_headers).status_code == 401

    # Admin deletes self
    del_self = client.delete(f"/api/admin/users/{admin1['id']}", headers=admin1_headers)
    assert del_self.status_code == 200
    assert client.get("/api/users/me", headers=admin1_headers).status_code == 401
