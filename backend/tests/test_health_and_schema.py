from datetime import datetime, timedelta, timezone
import os

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import inspect
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

from app.database import Base, create_db_engine, get_db, init_db
from app.main import create_app
from app.models import UnlockLog, User, UserSession


@pytest.fixture()
def db_session():
    test_url = os.getenv("TEST_DATABASE_URL", "sqlite:///:memory:")
    test_engine = create_db_engine(test_url)
    init_db(test_engine)
    TestingSessionLocal = sessionmaker(
        bind=test_engine, autoflush=False, autocommit=False, expire_on_commit=False
    )
    session = TestingSessionLocal()
    try:
        yield session, test_engine
    finally:
        session.close()
        Base.metadata.drop_all(bind=test_engine)
        test_engine.dispose()


def test_health_endpoint_ok(db_session):
    session, _engine = db_session
    app = create_app()

    def _override_get_db():
        yield session

    app.dependency_overrides[get_db] = _override_get_db
    client = TestClient(app)

    response = client.get("/api/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "database": "connected"}


def test_tables_exist(db_session):
    _session, test_engine = db_session
    tables = set(inspect(test_engine).get_table_names())
    assert {"users", "sessions", "unlock_logs"}.issubset(tables)
    assert "user_lock_pins" not in tables


def test_unique_username_constraint(db_session):
    session, _engine = db_session
    session.add(User(username="alice", password_hash="$2b$12$fakehash", role="user"))
    session.commit()

    session.add(User(username="alice", password_hash="$2b$12$otherhash", role="admin"))
    with pytest.raises(IntegrityError):
        session.commit()
    session.rollback()


def test_role_check_constraint(db_session):
    session, _engine = db_session
    session.add(User(username="bob", password_hash="$2b$12$fakehash", role="superadmin"))
    with pytest.raises(IntegrityError):
        session.commit()
    session.rollback()


def test_deleting_user_cascades_sessions_and_nulls_unlock_logs(db_session):
    session, _engine = db_session
    user = User(username="charlie", password_hash="$2b$12$fakehash", role="user")
    session.add(user)
    session.commit()

    user_session = UserSession(
        user_id=user.id,
        expires_at=datetime.now(timezone.utc) + timedelta(hours=24),
    )
    log_entry = UnlockLog(
        user_id=user.id,
        event_type="REMOTE_OPEN",
        source="WEB",
        success=True,
    )
    session.add_all([user_session, log_entry])
    session.commit()

    log_id = log_entry.id
    token_id = user_session.token_id

    session.delete(user)
    session.commit()
    session.expire_all()

    assert session.get(UserSession, token_id) is None
    persisted_log = session.get(UnlockLog, log_id)
    assert persisted_log is not None
    assert persisted_log.user_id is None
