import hashlib
import os

from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import sessionmaker

from app.config import Settings
from app.database import Base, create_db_engine, get_db, init_db
from app.main import create_app
from app.models import EnrolmentRecording
from app.services.mqtt_bridge import MqttBridgeService, parse_wand_event
from app.services.ws_hub import WebSocketHub
from tests.helpers import FakeMqttClient

DEVICE_TOKEN = "test-device-token-0123456789abcdefghijklmnop"
DEVICE = {"Authorization": f"Bearer {DEVICE_TOKEN}"}


def _make_app(device_token_sha256: str = hashlib.sha256(DEVICE_TOKEN.encode()).hexdigest()):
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
        device_token_sha256=device_token_sha256,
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


class _Harness:
    def __init__(self, **kwargs):
        self.app, self.engine = _make_app(**kwargs)

    def __enter__(self) -> TestClient:
        self.client = TestClient(self.app).__enter__()
        self.client.app.state.mqtt_bridge._client = FakeMqttClient()  # a broker that takes every publish
        return self.client

    def __exit__(self, *exc):
        self.client.__exit__(*exc)
        Base.metadata.drop_all(bind=self.engine)
        self.engine.dispose()


def _sign_in(client: TestClient, username: str) -> dict[str, str]:
    password = f"{username}-password"
    assert client.post("/api/auth/register", json={"username": username, "password": password}).status_code == 201
    login = client.post("/api/auth/login", json={"username": username, "password": password})
    return {"Authorization": f"Bearer {login.json()['token_id']}"}


def test_download_needs_the_device_token():
    with _Harness() as client:
        assert client.get("/api/device/enrolment-recordings").status_code == 401
        user = _sign_in(client, "alice")
        assert client.get("/api/device/enrolment-recordings", headers=user).status_code == 401
        wrong = {"Authorization": "Bearer not-the-device-token"}
        assert client.get("/api/device/enrolment-recordings", headers=wrong).status_code == 401
        assert client.get("/api/device/enrolment-recordings", headers=DEVICE).status_code == 200


def test_empty_device_token_setting_accepts_no_device():
    with _Harness(device_token_sha256="") as client:
        assert client.get("/api/device/enrolment-recordings", headers=DEVICE).status_code == 401
        empty = {"Authorization": "Bearer "}
        assert client.get("/api/device/enrolment-recordings", headers=empty).status_code == 401


def test_device_token_is_refused_by_user_endpoints():
    with _Harness() as client:
        assert client.get("/api/users/me", headers=DEVICE).status_code == 401
        assert client.post("/api/enrolment", headers=DEVICE).status_code == 401
        assert client.get("/api/enrolment", headers=DEVICE).status_code == 401


def _recording(seed: int) -> str:
    """A short recording in the format ml/collect.py writes: header, lead-in rows (btn 0), gesture rows (btn 1)."""
    rows = ["ax,ay,az,gx,gy,gz,btn"]
    rows += [f"{seed},-{seed},16384,0,0,0,0" for _ in range(5)]
    rows += [f"{seed + i},-32768,32767,{i},{-i},7,1" for i in range(30)]
    return "\r\n".join(rows) + "\r\n"


def _upload(client: TestClient, slot: int, take: int, csv_text: str, headers=DEVICE):
    return client.put(
        f"/api/device/enrolment-recordings/{slot}/{take}",
        content=csv_text,
        headers={**headers, "Content-Type": "text/csv"},
    )


def _enrol(client: TestClient, user: dict[str, str], seed: int) -> int:
    """Open an enrolment for the user, upload all five recordings, release the wand; returns the slot."""
    start = client.post("/api/enrolment", headers=user)
    assert start.status_code == 201
    slot = start.json()["slot"]
    for take in range(1, 6):
        assert _upload(client, slot, take, _recording(seed + take)).status_code == 200
    assert client.delete(f"/api/gesture-capture/{start.json()['capture_token']}", headers=user).status_code == 200
    return slot


def test_an_enrolled_user_is_downloaded_with_their_slot_and_recordings_as_received():
    with _Harness() as client:
        alice = _sign_in(client, "alice")
        assert client.get("/api/enrolment", headers=alice).json() == {"enrolling": False, "recordings_stored": 0, "enrolled": False}

        start = client.post("/api/enrolment", headers=alice)
        assert start.status_code == 201
        slot = start.json()["slot"]
        for take in range(1, 6):
            res = _upload(client, slot, take, _recording(100 + take))
            assert res.status_code == 200
            assert res.json() == {"slot": slot, "take": take}
            assert client.get("/api/enrolment", headers=alice).json() == {"enrolling": True, "recordings_stored": take, "enrolled": take == 5}

        download = client.get("/api/device/enrolment-recordings", headers=DEVICE)
        assert download.json() == [{"slot": slot, "recordings": [_recording(101), _recording(102), _recording(103), _recording(104), _recording(105)]}]


def test_an_unfinished_enrolment_is_not_downloaded():
    with _Harness() as client:
        alice = _sign_in(client, "alice")
        slot = client.post("/api/enrolment", headers=alice).json()["slot"]
        for take in range(1, 5):
            assert _upload(client, slot, take, _recording(take)).status_code == 200
        assert client.get("/api/device/enrolment-recordings", headers=DEVICE).json() == []


def test_upload_is_refused_to_a_user_session_and_outside_the_open_enrolment():
    with _Harness() as client:
        alice = _sign_in(client, "alice")
        assert _upload(client, 1, 1, _recording(1)).status_code == 409  # nobody is enrolling

        start = client.post("/api/enrolment", headers=alice).json()
        slot = start["slot"]
        assert _upload(client, slot, 1, _recording(1), headers=alice).status_code == 401
        assert _upload(client, slot + 1, 1, _recording(1)).status_code == 409
        assert _upload(client, slot, 6, _recording(1)).status_code == 422
        assert _upload(client, slot, 0, _recording(1)).status_code == 422

        client.delete(f"/api/gesture-capture/{start['capture_token']}", headers=alice)
        assert _upload(client, slot, 1, _recording(1)).status_code == 409  # the wand was released
        assert client.get("/api/enrolment", headers=alice).json() == {"enrolling": False, "recordings_stored": 0, "enrolled": False}


def test_a_malformed_recording_is_never_stored():
    good = _recording(1)
    bad_recordings = [
        "",
        good.replace("ax,ay,az,gx,gy,gz,btn", "ax,ay,az,gx,gy,gz"),  # wrong header
        "ax,ay,az,gx,gy,gz,btn\r\n",  # no rows
        good + "1,2,3,4,5,6\r\n",  # six columns
        good + "1,2,3,4,5,6,2\r\n",  # btn not 0 or 1
        good + "32768,0,0,0,0,0,1\r\n",  # outside int16
        good + "a,0,0,0,0,0,1\r\n",  # not an integer
        "ax,ay,az,gx,gy,gz,btn\r\n" + "0,0,0,0,0,0,1\r\n" * 601,  # longer than ml/collect.py allows
        "ax,ay,az,gx,gy,gz,btn\r\n" + "0,0,0,0,0,0,1\r\n" * 29,  # shorter than ml/collect.py allows
        "ax,ay,az,gx,gy,gz,btn\r\n" + "0,0,0,0,0,0,0\r\n" * 6 + "0,0,0,0,0,0,1\r\n" * 30,  # lead-in too long
        good + "0,0,0,0,0,0,0\r\n",  # btn released inside the gesture
        "\xe9".join(good.split(",", 1)),  # not ASCII
    ]
    with _Harness() as client:
        alice = _sign_in(client, "alice")
        slot = client.post("/api/enrolment", headers=alice).json()["slot"]
        for bad in bad_recordings:
            assert _upload(client, slot, 1, bad).status_code in (413, 422), bad[-40:]
        assert client.get("/api/enrolment", headers=alice).json()["recordings_stored"] == 0


def test_the_longest_recording_ml_collect_keeps_is_stored():
    longest = "-32768," * 6
    csv_text = "ax,ay,az,gx,gy,gz,btn\r\n" + f"{longest}0\r\n" * 5 + f"{longest}1\r\n" * 600  # six seconds
    with _Harness() as client:
        alice = _sign_in(client, "alice")
        slot = client.post("/api/enrolment", headers=alice).json()["slot"]
        assert _upload(client, slot, 1, csv_text).status_code == 200


def test_a_take_sent_again_replaces_the_earlier_copy():
    with _Harness() as client:
        alice = _sign_in(client, "alice")
        slot = client.post("/api/enrolment", headers=alice).json()["slot"]
        for take in range(1, 6):
            assert _upload(client, slot, take, _recording(take)).status_code == 200
        assert _upload(client, slot, 3, _recording(99)).status_code == 200

        assert client.get("/api/enrolment", headers=alice).json()["recordings_stored"] == 5
        download = client.get("/api/device/enrolment-recordings", headers=DEVICE).json()
        assert download == [{"slot": slot, "recordings": [_recording(1), _recording(2), _recording(99), _recording(4), _recording(5)]}]


def test_enrolment_reserves_the_wand():
    with _Harness() as client:
        alice = _sign_in(client, "alice")
        bob = _sign_in(client, "bob")
        start = client.post("/api/enrolment", headers=alice).json()
        assert start["expires_in_seconds"] == Settings().enrolment_ttl_seconds

        assert client.post("/api/enrolment", headers=bob).json() == {"detail": "wand busy"}
        assert client.get("/api/enrolment", headers=bob).json() == {"enrolling": False, "recordings_stored": 0, "enrolled": False}

        client.delete(f"/api/gesture-capture/{start['capture_token']}", headers=alice)
        bob_start = client.post("/api/enrolment", headers=bob).json()
        assert client.post("/api/enrolment", headers=alice).status_code == 409
        assert _upload(client, start["slot"], 1, _recording(1)).status_code == 409  # only the slot holding the wand takes uploads
        client.delete(f"/api/gesture-capture/{bob_start['capture_token']}", headers=bob)


def _bridge(retired: list[int]) -> MqttBridgeService:
    return MqttBridgeService(settings=Settings(mqtt_enabled=False), ws_hub=WebSocketHub(), retired_slots=lambda: retired)


def test_enrolment_tells_the_lock_to_start_and_stop():
    with _Harness() as client:
        fake = client.app.state.mqtt_bridge._client
        alice = _sign_in(client, "alice")
        first = client.post("/api/enrolment", headers=alice).json()
        assert fake.commands() == [f"ENROL {first['slot']}"]

        assert client.delete("/api/enrolment", headers=alice).status_code == 200
        assert fake.commands()[-1] == "ENROL STOP"
        client.delete("/api/enrolment", headers=alice)  # nothing held, so nothing to stop
        assert len(fake.commands()) == 2

        second = client.post("/api/enrolment", headers=alice).json()
        assert fake.commands()[-1] == f"ENROL {second['slot']}"
        client.delete(f"/api/gesture-capture/{second['capture_token']}", headers=alice)
        assert fake.commands()[-1] == "ENROL STOP"


def test_an_enrolment_the_lock_cannot_hear_fails_and_frees_the_wand():
    with _Harness() as client:
        client.app.state.mqtt_bridge._client = None  # no broker
        alice = _sign_in(client, "alice")
        assert client.post("/api/enrolment", headers=alice).status_code == 503
        assert client.get("/api/enrolment/details", headers=alice).json()["wand_busy_by_other"] is False

        client.app.state.mqtt_bridge._client = FakeMqttClient()
        assert client.post("/api/enrolment", headers=alice).status_code == 201


def test_bridge_publishes_the_retired_list_retained_at_qos_1_on_connect():
    fake = FakeMqttClient()
    _bridge([4, 9, 12])._on_connect(fake, None, None, "Success", None)
    assert fake.retired() == [("wand/retired", "4 9 12", 1, True)]


def test_bridge_never_publishes_an_empty_retired_list():
    fake = FakeMqttClient()
    bridge = _bridge([])
    bridge._on_connect(fake, None, None, "Success", None)
    bridge._client = fake
    bridge.publish_retired_slots()
    assert fake.retired() == []


def test_deleted_users_slots_are_retired_published_and_never_reused():
    with _Harness() as client:
        fake = FakeMqttClient()
        client.app.state.mqtt_bridge._client = fake
        admin = _sign_in(client, "admin")  # the first account is the admin
        alice = _sign_in(client, "alice")
        bob = _sign_in(client, "bob")
        alice_slot = _enrol(client, alice, 10)
        bob_slot = _enrol(client, bob, 20)

        assert client.delete("/api/users/me", headers=alice).status_code == 200
        assert fake.retired() == [("wand/retired", f"{alice_slot}", 1, True)]
        bob_id = client.get("/api/users/me", headers=bob).json()["id"]
        assert client.delete(f"/api/admin/users/{bob_id}", headers=admin).status_code == 200
        assert fake.retired()[-1] == ("wand/retired", f"{alice_slot} {bob_slot}", 1, True)
        assert client.get("/api/device/enrolment-recordings", headers=DEVICE).json() == []

        carol = _sign_in(client, "carol")
        carol_slot = _enrol(client, carol, 30)
        assert carol_slot not in (alice_slot, bob_slot)
        assert [s["slot"] for s in client.get("/api/device/enrolment-recordings", headers=DEVICE).json()] == [carol_slot]

    # The deleted users' recordings went with them; only their retired slots remain.
    with _Harness() as client:
        _sign_in(client, "admin")
        alice = _sign_in(client, "alice")
        _enrol(client, alice, 10)
        assert client.delete("/api/users/me", headers=alice).status_code == 200
        with client.app.state.session_factory() as db:
            assert db.scalar(select(func.count()).select_from(EnrolmentRecording)) == 0


def test_enrolling_again_keeps_the_old_gesture_until_the_new_one_is_complete():
    with _Harness() as client:
        fake = FakeMqttClient()
        client.app.state.mqtt_bridge._client = fake
        alice = _sign_in(client, "alice")
        old_slot = _enrol(client, alice, 10)

        # An abandoned attempt leaves the old gesture in place.
        abandoned = client.post("/api/enrolment", headers=alice).json()
        assert _upload(client, abandoned["slot"], 1, _recording(1)).status_code == 200
        client.delete(f"/api/gesture-capture/{abandoned['capture_token']}", headers=alice)
        assert client.get("/api/enrolment", headers=alice).json() == {
            "enrolling": False, "recordings_stored": 0, "enrolled": True,
        }

        start = client.post("/api/enrolment", headers=alice).json()
        assert start["slot"] not in (old_slot, abandoned["slot"])
        assert _upload(client, old_slot, 1, _recording(1)).status_code == 409
        for take in range(1, 5):
            assert _upload(client, start["slot"], take, _recording(20 + take)).status_code == 200
        assert client.get("/api/enrolment", headers=alice).json() == {
            "enrolling": True, "recordings_stored": 4, "enrolled": True,
        }
        assert fake.retired() == []
        assert [s["slot"] for s in client.get("/api/device/enrolment-recordings", headers=DEVICE).json()] == [old_slot]

        assert _upload(client, start["slot"], 5, _recording(25)).status_code == 200
        assert fake.retired() == [("wand/retired", f"{old_slot} {abandoned['slot']}", 1, True)]
        assert [s["slot"] for s in client.get("/api/device/enrolment-recordings", headers=DEVICE).json()] == [start["slot"]]
        assert _upload(client, start["slot"], 5, _recording(25)).status_code == 200  # a resend retires nothing more
        assert len(fake.retired()) == 1


def test_no_user_or_admin_response_contains_a_recordings_samples():
    sample = "12346,-32768,32767"  # a row fragment only _recording(12345) contains
    with _Harness() as client:
        admin = _sign_in(client, "admin")
        alice = _sign_in(client, "alice")
        start = client.post("/api/enrolment", headers=alice)
        responses = [start]
        for take in range(1, 6):
            upload = _upload(client, start.json()["slot"], take, _recording(12345))
            assert sample in _recording(12345) and upload.status_code == 200
            responses.append(upload)
        for headers in (admin, alice):
            for path in ("/api/users/me", "/api/enrolment", "/api/enrolment/details", "/api/auth/session",
                         "/api/lock/status", "/api/lock/logs", "/api/admin/users"):
                responses.append(client.get(path, headers=headers))
        assert all(sample not in r.text for r in responses)
        assert sample in client.get("/api/device/enrolment-recordings", headers=DEVICE).text


def _wand(client: TestClient, *lines: str) -> None:
    for line in lines:
        client.app.state.mqtt_bridge.handle_incoming_message("wand/events", line)


def _hardware_log(client: TestClient, admin: dict[str, str]) -> list[tuple[str, str | None]]:
    """Hardware rows of the unlock log, oldest first, as (event_type, username)."""
    logs = client.get("/api/lock/logs", headers=admin).json()
    return [(e["event_type"], e["username"]) for e in reversed(logs) if e["source"] == "HARDWARE"]


def test_an_unlock_right_after_a_match_names_the_matched_user():
    with _Harness() as client:
        admin = _sign_in(client, "admin")
        alice = _sign_in(client, "alice")
        slot = _enrol(client, alice, 10)

        _wand(client, f"MATCH {slot}", "UNLOCK OK")
        assert _hardware_log(client, admin) == [("UNLOCK_OK", "alice")]
        assert [e["event_type"] for e in client.get("/api/lock/logs", headers=alice).json()] == ["UNLOCK_OK"]


def test_a_no_match_is_a_failed_attempt_and_an_unsure_is_not():
    with _Harness() as client:
        admin = _sign_in(client, "admin")
        _wand(client, "UNSURE", "NO MATCH", "UNSURE")
        assert _hardware_log(client, admin) == [("UNLOCK_FAIL", None)]


def test_a_match_pairs_only_with_the_unlock_line_right_after_it(monkeypatch):
    with _Harness() as client:
        admin = _sign_in(client, "admin")
        alice = _sign_in(client, "alice")
        slot = _enrol(client, alice, 10)

        _wand(client, f"MATCH {slot}", "UNLOCK FAIL")  # a refused relay still names who tried
        _wand(client, "UNLOCK OK")  # no MATCH before it: a remote OPEN or a lost MATCH line
        _wand(client, f"MATCH {slot}")  # no unlock after it: nothing to log
        _wand(client, f"MATCH {slot}", "UNSURE", "UNLOCK OK")  # another line in between ends the match
        _wand(client, f"MATCH {slot}", "GESTURE 2", "UNLOCK OK")  # so does a line nobody parses any more
        _wand(client, f"MATCH {slot}", "NO MATCH")  # a no match is never credited to anyone
        _wand(client, "MATCH \u00b2", "MATCH x", "UNLOCK OK")  # a malformed MATCH is ignored, not a crash
        assert _hardware_log(client, admin) == [
            ("UNLOCK_FAIL", "alice"),
            ("UNLOCK_OK", None),
            ("UNLOCK_OK", None),
            ("UNLOCK_OK", None),
            ("UNLOCK_FAIL", None),
            ("UNLOCK_OK", None),
        ]

        now = [1000.0]
        monkeypatch.setattr("app.services.mqtt_bridge.time.monotonic", lambda: now[0])
        _wand(client, f"MATCH {slot}")
        now[0] += 5.0
        _wand(client, "UNLOCK OK")  # 5 s later still pairs
        _wand(client, f"MATCH {slot}")
        now[0] += 5.1
        _wand(client, "UNLOCK OK")  # past the window it does not
        assert _hardware_log(client, admin)[-2:] == [("UNLOCK_OK", "alice"), ("UNLOCK_OK", None)]


def test_a_match_on_a_retired_slot_names_no_user():
    with _Harness() as client:
        admin = _sign_in(client, "admin")
        alice = _sign_in(client, "alice")
        slot = _enrol(client, alice, 10)
        assert client.delete("/api/users/me", headers=alice).status_code == 200

        _wand(client, f"MATCH {slot}", "UNLOCK OK", "MATCH 999", "UNLOCK OK")
        assert _hardware_log(client, admin) == [("UNLOCK_OK", None), ("UNLOCK_OK", None)]


def test_a_remote_open_ends_a_pending_match():
    with _Harness() as client:
        client.app.state.mqtt_bridge._client = FakeMqttClient()
        admin = _sign_in(client, "admin")
        alice = _sign_in(client, "alice")
        slot = _enrol(client, alice, 10)

        _wand(client, f"MATCH {slot}")  # the lock refused to open, so no UNLOCK followed
        assert client.post("/api/lock/unlock", headers=admin).status_code == 200
        _wand(client, "UNLOCK OK")  # the remote open's own unlock
        assert _hardware_log(client, admin) == [("UNLOCK_OK", None)]


def test_enrolment_details_tracks_takes_refusals_wand_busy_and_lock_rebuild():
    with _Harness() as client:
        assert client.get("/api/enrolment/details", headers=DEVICE).status_code == 401
        admin = _sign_in(client, "admin")
        alice = _sign_in(client, "alice")
        bob = _sign_in(client, "bob")

        initial = client.get("/api/enrolment/details", headers=alice)
        assert initial.status_code == 200
        body = initial.json()
        assert body["enrolled"] is False
        assert body["lock_rebuilt"] is False
        assert body["enrolling"] is False
        assert body["wand_busy_by_other"] is False
        assert body["takes_required"] == 5
        assert len(body["takes"]) == 5
        assert all(t["status"] == "pending" for t in body["takes"])
        assert body["prerequisites"] == {
            "mqtt_enabled": False,
            "mqtt_connected": True,
            "device_online": False,
            "device_auth_configured": True,
        }

        # Alice starts enrolment; Bob sees wand_busy_by_other and cannot cancel Alice's reservation.
        start = client.post("/api/enrolment", headers=alice).json()
        slot = start["slot"]
        bob_details = client.get("/api/enrolment/details", headers=bob).json()
        assert bob_details["enrolling"] is False
        assert bob_details["wand_busy_by_other"] is True
        assert bob_details["enrolment_slot"] is None

        assert client.delete("/api/enrolment", headers=bob).status_code == 200
        assert client.get("/api/enrolment", headers=alice).json()["enrolling"] is True

        # Refused take (too short) is visible on /api/enrolment/details without exposing samples.
        short_csv = "ax,ay,az,gx,gy,gz,btn\r\n" + "1234,0,0,0,0,0,1\r\n" * 10
        assert _upload(client, slot, 1, short_csv).status_code == 422
        after_refusal = client.get("/api/enrolment/details", headers=alice).json()
        assert after_refusal["recordings_stored"] == 0
        assert after_refusal["takes"][0]["status"] == "refused"
        assert after_refusal["takes"][0]["reason"] is not None
        assert "1234" not in str(after_refusal)

        # Non-ASCII refusal never leaks raw body bytes in detail or feedback.
        bad_ascii = "ax,ay,az,gx,gy,gz,btn\r\n9999,\xe9,0,0,0,0,1\r\n"
        bad_res = _upload(client, slot, 1, bad_ascii)
        assert bad_res.status_code == 422
        assert "9999" not in bad_res.text

        # Repeating take 1..5 succeeds, records 0.3s duration, and marks enrolled (not yet rebuilt).
        for take in range(1, 6):
            assert _upload(client, slot, take, _recording(50 + take)).status_code == 200

        done = client.get("/api/enrolment/details", headers=alice).json()
        assert done["enrolled"] is True
        assert done["lock_rebuilt"] is False
        assert done["recordings_stored"] == 5
        assert all(t["status"] == "accepted" and t["duration_seconds"] == 0.3 for t in done["takes"])
        admin_alice = next(u for u in client.get("/api/admin/users", headers=admin).json() if u["username"] == "alice")
        assert admin_alice["enrolled"] is True
        assert admin_alice["lock_rebuilt"] is False
        me_alice = client.get("/api/users/me", headers=alice).json()
        assert "enrolled" not in me_alice
        assert "lock_rebuilt" not in me_alice

        # Downloading recordings alone does NOT mark the slot synced (rebuild might fail on the STM32).
        assert client.get("/api/device/enrolment-recordings", headers=DEVICE).status_code == 200
        assert client.get("/api/enrolment/details", headers=alice).json()["lock_rebuilt"] is False
        admin_alice = next(u for u in client.get("/api/admin/users", headers=admin).json() if u["username"] == "alice")
        assert admin_alice["lock_rebuilt"] is False

        # Once the lock finishes rebuilding and publishes REBUILD DONE, lock_rebuilt becomes True.
        _wand(client, "REBUILD DONE")
        rebuilt = client.get("/api/enrolment/details", headers=alice).json()
        assert rebuilt["enrolled"] is True
        assert rebuilt["lock_rebuilt"] is True
        assert rebuilt["lock_rebuilt_at"] is not None
        admin_alice = next(u for u in client.get("/api/admin/users", headers=admin).json() if u["username"] == "alice")
        assert admin_alice["lock_rebuilt"] is True

        # Resending/replacing a take clears lock_rebuilt AND drops the slot from any in-flight rebuild.
        assert client.get("/api/device/enrolment-recordings", headers=DEVICE).status_code == 200
        assert _upload(client, slot, 3, _recording(200)).status_code == 200
        assert client.get("/api/enrolment/details", headers=alice).json()["lock_rebuilt"] is False
        _wand(client, "REBUILD DONE")  # belongs to the download before take 3 was replaced
        assert client.get("/api/enrolment/details", headers=alice).json()["lock_rebuilt"] is False

        # A fresh download + REBUILD DONE marks it synced again.
        assert client.get("/api/device/enrolment-recordings", headers=DEVICE).status_code == 200
        _wand(client, "REBUILD DONE")
        assert client.get("/api/enrolment/details", headers=alice).json()["lock_rebuilt"] is True

        # Alice cancelling/finishing her own enrolment via DELETE /api/enrolment releases the wand.
        assert client.delete("/api/enrolment", headers=alice).status_code == 200
        assert client.get("/api/enrolment", headers=alice).json()["enrolling"] is False


def test_enrolment_take_ws_events_are_private_to_enrolling_user_and_never_contain_samples():
    sample = "12346,-32768,32767"
    with _Harness() as client:
        admin = _sign_in(client, "admin")
        alice = _sign_in(client, "alice")
        admin_token = admin["Authorization"].split()[1]
        alice_token = alice["Authorization"].split()[1]

        start = client.post("/api/enrolment", headers=alice).json()
        slot = start["slot"]

        with client.websocket_connect(f"/ws/events?token={alice_token}") as ws_alice:
            with client.websocket_connect(f"/ws/events?token={admin_token}") as ws_admin:
                # 1. Refused take -> only Alice gets enrolment_take
                short_csv = "ax,ay,az,gx,gy,gz,btn\r\n" + f"{sample},0,0,0,1\r\n" * 5
                assert _upload(client, slot, 1, short_csv).status_code == 422
                msg_refused = ws_alice.receive_json()
                assert msg_refused["type"] == "enrolment_take"
                assert msg_refused["take"] == 1
                assert msg_refused["status"] == "refused"
                assert sample not in str(msg_refused)

                # 2. Accepted takes 1..5 -> Alice gets accepted events with duration only
                for take in range(1, 6):
                    assert _upload(client, slot, take, _recording(12345)).status_code == 200
                    msg_ok = ws_alice.receive_json()
                    assert msg_ok["type"] == "enrolment_take"
                    assert msg_ok["take"] == take
                    assert msg_ok["status"] == "accepted"
                    assert msg_ok["duration_seconds"] == 0.3
                    assert msg_ok["recordings_stored"] == take
                    assert msg_ok["completed"] is (take == 5)
                    assert sample not in str(msg_ok)

                # 3. Download + REBUILD DONE broadcasts lock_rebuilt to both; admin must NOT have received any enrolment_take
                assert client.get("/api/device/enrolment-recordings", headers=DEVICE).status_code == 200
                _wand(client, "REBUILD DONE")
                admin_msg = ws_admin.receive_json()
                alice_rebuilt = ws_alice.receive_json()
                assert admin_msg["type"] == "lock_rebuilt"
                assert alice_rebuilt["type"] == "lock_rebuilt"
                assert sample not in str(admin_msg)


def test_try_lines_are_parsed_strictly():
    event = parse_wand_event("TRY 7 REDO 3")
    assert (event["type"], event["slot"], event["result"], event["try"]) == ("enrolment_try", 7, "redo", 3)
    assert parse_wand_event("TRY 2147483647 AGREED 5")["slot"] == 2147483647
    assert parse_wand_event("TRY 7 FAILED 5")["result"] == "failed"
    for bad in (
        "TRY 7 TAKEN 0",
        "TRY 7 TAKEN 6",
        "TRY 7 TAKEN",
        "TRY 7 TAKEN 2 3",
        "TRY x TAKEN 2",
        "TRY -1 TAKEN 2",
        "TRY ٣ TAKEN 2",  # an Arabic-Indic digit
        "TRY 7 SKIPPED 2",
        "TRY 7 taken 2",
    ):
        assert parse_wand_event(bad) is None, bad


def test_enrolment_details_follow_the_locks_try_lines():
    with _Harness() as client:
        alice = _sign_in(client, "alice")

        def details():
            return client.get("/api/enrolment/details", headers=alice).json()

        assert details()["tries"] == [] and details()["try_result"] is None  # not enrolling
        slot = client.post("/api/enrolment", headers=alice).json()["slot"]
        assert details()["tries"] == ["pending"] * 5

        _wand(client, f"TRY {slot} TAKEN 1", f"TRY {slot} TAKEN 2", f"TRY {slot} AGAIN 3")
        assert details()["tries"] == ["recorded", "recorded", "again", "pending", "pending"]
        assert details()["try_result"] == "again"

        _wand(client, f"TRY {slot} TAKEN 3", f"TRY {slot} TAKEN 4", f"TRY {slot} REDO 2")
        assert details()["tries"] == ["recorded", "unlike", "recorded", "recorded", "recorded"]
        assert details()["try_result"] == "redo"

        _wand(client, f"TRY {slot} AGAIN 2")  # the redone try was no use either: the others stay recorded
        assert details()["tries"] == ["recorded", "again", "recorded", "recorded", "recorded"]

        _wand(client, f"TRY {slot} AGREED 5")
        assert details()["tries"] == ["recorded"] * 5 and details()["try_result"] == "agreed"

        _wand(client, f"TRY {slot} FAILED 5")  # the takes never got across: the dashboard must stop waiting
        assert details()["tries"] == ["recorded"] * 5 and details()["try_result"] == "failed"

        _wand(client, f"TRY {slot} COMMON 1")
        assert details()["tries"] == ["pending"] * 5 and details()["try_result"] == "common"

        # Nothing was uploaded, so no take is stored or refused on account of a try
        assert details()["recordings_stored"] == 0
        assert {t["status"] for t in details()["takes"]} == {"pending"}

        _wand(client, f"TRY {slot + 1} TAKEN 1")  # a stale line for another slot is ignored
        assert details()["tries"] == ["pending"] * 5

        client.delete("/api/enrolment", headers=alice)
        _wand(client, f"TRY {slot} TAKEN 1")  # nothing is enrolling now
        assert details()["tries"] == []


def test_enrolment_try_ws_events_are_private_to_enrolling_user():
    with _Harness() as client:
        admin = _sign_in(client, "admin")  # the first account is the admin; alice and bob are plain users
        alice = _sign_in(client, "alice")
        bob = _sign_in(client, "bob")
        tokens = {name: h["Authorization"].split()[1] for name, h in (("admin", admin), ("alice", alice), ("bob", bob))}
        slot = client.post("/api/enrolment", headers=alice).json()["slot"]

        with client.websocket_connect(f"/ws/events?token={tokens['alice']}") as ws_alice:
            with client.websocket_connect(f"/ws/events?token={tokens['admin']}") as ws_admin:
                with client.websocket_connect(f"/ws/events?token={tokens['bob']}") as ws_bob:
                    _wand(client, f"TRY {slot} TAKEN 1")
                    # device_status goes to everyone, after the try, so a first message of device_status
                    # shows that neither the admin nor bob was sent the try
                    client.app.state.mqtt_bridge.handle_incoming_message("wand/status", "online")

                    msg = ws_alice.receive_json()
                    assert msg["type"] == "enrolment_try"
                    assert (msg["slot"], msg["result"], msg["try"]) == (slot, "taken", 1)
                    assert ws_alice.receive_json()["type"] == "device_status"
                    assert ws_admin.receive_json()["type"] == "device_status"
                    assert ws_bob.receive_json()["type"] == "device_status"


def test_match_event_marks_enrolled_slot_as_synced_to_lock():
    with _Harness() as client:
        _sign_in(client, "admin")
        alice = _sign_in(client, "alice")
        slot = _enrol(client, alice, 10)
        assert client.get("/api/enrolment/details", headers=alice).json()["lock_rebuilt"] is False

        _wand(client, f"MATCH {slot}", "UNLOCK OK")
        assert client.get("/api/enrolment/details", headers=alice).json()["lock_rebuilt"] is True
