"""Helpers shared by the API tests."""

from fastapi.testclient import TestClient
from sqlalchemy import select

from app.models import User


def force_role(client: TestClient, username: str, role: str) -> None:
    """Set a user's role straight in the database.

    Registration decides the role itself (first account admin, everyone else a user), so a test
    that needs a particular role has to say so out of band, the way a real admin would with
    PATCH /api/admin/users/{user_id}.
    """
    with client.app.state.session_factory() as db:
        user = db.scalar(select(User).where(User.username == username))
        assert user is not None, f"no such user: {username}"
        user.role = role
        db.commit()
