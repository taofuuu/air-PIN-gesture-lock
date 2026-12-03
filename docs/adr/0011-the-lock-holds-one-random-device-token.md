---
Status: proposed
---

# The lock signs in to the backend with one random token compiled into the ESP32

[ADR 0009](0009-enrolment-recordings-travel-as-the-collect-csv.md) has the lock upload enrolment
recordings and download every user's recordings to rebuild
([ADR 0005](0005-enrolment-recordings-in-the-hosted-database.md)), over HTTPS and with a credential
of its own, never a user session, because the download reads every user's secret gesture. That puts
a secret in the firmware image. This decides what the secret is, how it reaches the board, how it is
rotated or revoked, and what it may do.

1. **The credential is a random device token, unique to the lock.** 32 random bytes, for example
   `python -c "import secrets; print(secrets.token_urlsafe(32))"`, sent as
   `Authorization: Bearer <token>` the way the dashboard sends a session token. It is not a session:
   it names no user and does not expire.
2. **It is compiled into the ESP32 sketch as `DEVICE_TOKEN` in `config.h`**, next to `MQTT_PASSWORD`.
   `config.h` is already gitignored and `config.example.h` carries a placeholder, so the token never
   reaches git. Only the ESP32 holds it; the STM32 has no network and never sees it.
3. **The backend keeps only the token's SHA-256, in a `DEVICE_TOKEN_SHA256` setting**, not in the
   database, and compares with `hmac.compare_digest`. A fast hash is enough because the token is
   random rather than chosen by a person. An empty setting accepts no device at all, so the device
   endpoints are closed until a token is set.
4. **Rotating and revoking are the same act.** Generate a new token, set its hash in the backend,
   restart it, and reflash the ESP32. From the restart on, the old token gets 401. A lost or stolen
   board is always a rotation, and of the MQTT password and Wi-Fi password too, because the same
   `config.h` holds all three.
5. **The token can do two things, and a user session can do neither.** It uploads an enrolment
   recording and downloads every enrolment recording for a rebuild. Those endpoints sit under their
   own prefix, `/api/device/`, depend on a `get_current_device` dependency, and accept no session
   token; every other endpoint keeps `get_current_session` and does not accept the device token. An
   upload is accepted only while a dashboard user holds an open enrolment (ADR 0009, item 1), and
   only into the slot that enrolment was given
   ([ADR 0008](0008-lock-reports-a-match-by-slot-number.md)). The token cannot create a user, pick
   a slot or add a recording nobody asked for.

## Considered options

- **Reuse the MQTT login.** Rejected. The broker checks MQTT logins, not the backend, so the backend
  would need its own copy of a password it does not own, and changing the broker password would break
  rebuilds until that copy changed too. It would also make the broker login, which every test board
  gets, a key to every secret gesture.
- **A client certificate (mutual TLS).** The strongest option on paper. Rejected because a hosted
  backend usually ends TLS at a proxy in front of the app, so the certificate never reaches FastAPI,
  and the sketch would need a key pair and a small CA of our own on top of ADR 0009's second root CA.
- **Provision the token after flashing**, into the ESP32's flash through a serial command or a setup
  page. Rejected for now. It keeps the secret out of the build, but needs a provisioning flow nobody
  has asked for, and with one lock reflashing to rotate is cheap. Worth reopening if locks multiply.
- **A table of devices in the database.** Rejected for now. The MQTT topics name no lock, so a
  deployment has exactly one; a one-row table plus endpoints to manage it buys nothing a setting does
  not. A second lock reopens it.

## Consequences

- Whoever holds the token can download every enrolment recording, which is every secret gesture. The
  token is as sensitive as the database (ADR 0005): it is never printed to the ESP32's serial log,
  never logged by the backend, and never shown in the dashboard.
- Anyone with the board in hand can read the token out of the ESP32's flash, which is not encrypted.
  Revoking it is the only protection once a board is gone, which is why item 4 treats a lost board as
  a rotation rather than an option.
- Between restarting the backend and reflashing the ESP32 the lock can neither enrol nor rebuild. A
  rebuild that cannot reach the database keeps the lock shut (ADR 0005), so a rotation during a model
  update keeps the door shut until both halves are done. Do them together.
- One token is one lock. A second lock needs a second setting or the devices table rejected above.
- The token adds no dependency: it rides on the HTTPS client and the backend's root CA that ADR 0009
  already requires.
- Telling the lock that a user was deleted does not use this token; it travels over MQTT
  ([ADR 0012](0012-the-lock-forgets-a-deleted-user-from-a-retained-list.md)).
