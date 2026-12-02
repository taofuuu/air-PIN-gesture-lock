---
Status: proposed
---

# Enrolment recordings travel as the CSV the tools already read

[ADR 0005](0005-enrolment-recordings-in-the-hosted-database.md) puts enrolment recordings in the
hosted database and has the lock rebuild its secret gestures from the recordings it downloads.
Nothing in the backend or the link protocol carries a recording in either direction, so that flow
does not exist yet. This decides who starts enrolment and how a recording reaches the database and
comes back.

A recording makes two hops each way. The IMU and the model run on the STM32 and only the ESP32 has
Wi-Fi, so every recording crosses the USART1 wire between the boards (interface 4) and then the
network between the ESP32 and the backend.

1. **The signed-in user starts enrolment from the dashboard**, which reserves the wand the way
   gesture capture already does: one wand, and a busy answer while someone else holds it. Signing in
   is a typed account password ([ADR 0007](0007-account-password-for-dashboard-sign-in.md)), so the
   person enrolling is already a known user.
2. **A recording keeps one format across every boundary**: the seven-column CSV that `ml/collect.py`
   writes and `ml/dataset.py` reads — `ax,ay,az,gx,gy,gz,btn` as int16 raw counts at 100 Hz, up to
   five lead-in rows with `btn` 0, then the gesture rows with `btn` 1, within the length limits
   `ml/collect.py` sets. The lock, the dashboard and `ml/` share one representation and nothing
   re-encodes samples.
3. **Between the boards, a recording crosses the interface 4 wire in a bulk transfer with its own
   framing, not as ordinary interface 4 lines.** There is no other path between the STM32 and the
   ESP32. But interface 4's messages are a dozen characters, and both ends read them into 64-byte
   line buffers and drop anything that is not a known line (`LINK_RX_BUF_SIZE` in `link.c`,
   `isValidProtocolLine()` in `esp32_bridge.ino`), so a recording needs a defined start, end and
   acknowledgement. The exact framing is left to the STM32 and ESP32 follow-ups; what this decides is
   that each recording is acknowledged on this hop too, so a corrupted take fails loudly.
4. **Between the ESP32 and the backend, recordings move over HTTPS in both directions, not over
   interface 5.** Interface 5 publishes from the ESP32 at QoS 0. A secret that has to be reproduced
   exactly is only worth sending over a transport that acknowledges each recording.
5. **The lock uses one credential of its own for both directions, never a user session.** Rebuilding
   covers every slot, so the download reads every user's secret. No user may be able to ask for
   that, and the upload is authenticated by the same credential rather than a second one.
6. **A recording is never shown back.** Not to its owner, not to an admin, not in an API response.
   ADR 0005 already says a recording is the secret itself: whoever sees one knows what to perform.

Sizes, measured on the recordings in `ml/data/`: a take on `main` averages about 2.5 KB and reaches
about 6 KB at the current two-second limit. Secret gestures need a longer limit — #43 raises it to six
seconds — where one take can reach about 18 KB. Five takes are therefore about 12 KB per user for
short gestures, which is the figure ADR 0005 assumes, and can be several times that for long ones.

## Considered options

- **Send recordings as ordinary interface 4 lines and on through `/ws/gestures`.** Rejected. That
  path carries one integer per gesture, and both ends of the wire would reject a CSV row as an
  unknown line. The wire itself is reused (item 3); the line protocol and the WebSocket are not.
- **A new MQTT topic, one recording per message.** Rejected on the strength of interface 5, which
  records that PubSubClient on the ESP32 can only publish at QoS 0: a recording could be dropped on
  a bad link with nothing anywhere to say so, and the library's packet buffer would have to be
  raised well past its default to carry a recording at all. An enrolment silently short one of five
  takes is worse than one that fails loudly.
- **A compact binary format for the wire.** Rejected. It is a third representation of the same
  samples, and `ml/` would need a reader for it to inspect what a lock actually stored. At 115200
  baud a typical 2.5 KB take crosses the wire in about 0.2 s, and even an 18 KB six-second take in
  under 2 s, which buys nothing worth a private format.
- **Enrol at the lock and keep the recordings in flash.** Already rejected by ADR 0005: a full-chip
  erase when flashing new firmware wipes them, and the users would be split between the lock and the
  dashboard that manages them.

## Consequences

- The database holds every user's secret gesture in reproducible form. ADR 0005 already calls that as
  sensitive as the lock itself; this decision adds that the upload and the download must both be
  confidential, or keeping the recordings anywhere is pointless.
- The lock needs a credential, so the firmware image now contains a secret. Where it comes from, and
  how it is rotated or revoked when a board is lost, is not answered here and needs its own decision.
- The ESP32 needs an HTTPS client, and the root CA of the backend's host to verify it. That is not
  necessarily the broker's: `MQTT_CA_CERT` is EMQX Cloud's DigiCert Global Root G2, and a backend
  hosted elsewhere may chain to a different root, so the sketch may need a second CA certificate.
  ADR 0005's download needs that same client, so enrolment and rebuilding share one dependency
  instead of adding two.
- Interface 4 gains a bulk mode. `link.c` on the STM32 and `esp32_bridge.ino` on the ESP32 both need
  it, and while a recording is crossing, ordinary lines such as `OPEN` must either wait or be
  interleaved by the framing — the follow-ups have to say which.
- Deleting a user has a second half. ADR 0006 says removing a user means deleting their secret
  gesture; with the recordings in the database, the lock also has to be told, or it keeps opening for
  that person until it next rebuilds.
- Enrolment needs the wand, the board and the network at the same time. Sign-in deliberately works
  with the board off (ADR 0007); enrolment cannot, so a broker outage stops new users being added
  while leaving the dashboard otherwise usable.
- The recordings do not limit how many users a lock holds, because under ADR 0005 they stay in the
  database: the lock's flash keeps only the description it builds from each user's recordings. What
  the lock needs is enough RAM to hold a recording while it rebuilds — up to about 18 KB for a
  six-second take, against the STM32F411's 128 KB — and enough flash for one description per slot.
  Nobody has worked out the size of a description yet, so the ceiling on users per lock is still
  unknown.
