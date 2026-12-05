"""Helpers shared by the API tests."""

from types import SimpleNamespace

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


class FakeMqttClient:
    """Stands in for paho's client at the bridge's edge and keeps what was published."""

    def __init__(self):
        self.published: list[tuple[str, str, int, bool]] = []

    def is_connected(self) -> bool:
        return True

    def loop_stop(self):
        pass

    def disconnect(self):
        pass

    def subscribe(self, *_args, **_kwargs):
        return (0, 1)

    def publish(self, topic, payload=None, qos=0, retain=False):
        self.published.append((topic, payload, qos, retain))
        return SimpleNamespace(rc=0)

    def retired(self) -> list[tuple[str, str, int, bool]]:
        return [p for p in self.published if p[0] == "wand/retired"]

    def commands(self) -> list[str]:
        return [p[1] for p in self.published if p[0] == "wand/cmd"]
