---
Status: proposed
---

# Enrolment recordings travel as the CSV the tools already read

[ADR 0005](0005-enrolment-recordings-in-the-hosted-database.md) puts enrolment recordings in the
hosted database and has the lock rebuild its secret gestures from the recordings it downloads.
Nothing in the backend or the link protocol carries a recording in either direction, so that flow
does not exist yet. This decides who starts enrolment and how a recording reaches the database and
comes back.

1. **The signed-in user starts enrolment from the dashboard**, which reserves the wand the way
   gesture capture already does: one wand, and a busy answer while someone else holds it. Signing in
   is a typed account password ([ADR 0007](0007-account-password-for-dashboard-sign-in.md)), so the
   person enrolling is already a known user.
2. **A recording keeps one format across every boundary**: the seven-column CSV that `ml/collect.py`
   writes and `ml/dataset.py` reads — `ax,ay,az,gx,gy,gz,btn` as int16 raw counts at 100 Hz, up to
   five lead-in rows with `btn` 0, then 30 to 200 rows with `btn` 1. The lock, the dashboard and
   `ml/` share one representation and nothing re-encodes samples.
3. **Recordings move over HTTPS, in both directions, and touch neither interface 4 nor interface 5.**
   A recording is about 2.5 KB, which is the wrong shape for a protocol whose other messages are a
   dozen characters, and interface 5 publishes from the ESP32 at QoS 0. A secret that has to be
   reproduced exactly is only worth sending over a transport that acknowledges each recording.
4. **The lock uses one credential of its own for both directions, never a user session.** Rebuilding
   covers every slot, so the download reads every user's secret. No user may be able to ask for
   that, and the upload is authenticated by the same credential rather than a second one.
5. **A recording is never shown back.** Not to its owner, not to an admin, not in an API response.
   ADR 0005 already says a recording is the secret itself: whoever sees one knows what to perform.

## Considered options

- **Reuse `/ws/gestures` and interface 4.** Rejected. That path carries one integer per gesture.
  Samples are three orders of magnitude larger, and widening a protocol built for short lines to
  carry kilobytes costs more than a transport that already exists.
- **A new MQTT topic, one recording per message.** Rejected on the strength of interface 5, which
  records that PubSubClient on the ESP32 can only publish at QoS 0: a recording could be dropped on
  a bad link with nothing anywhere to say so, and the library's packet buffer would have to be
  raised well past its default to carry 2.5 KB at all. An enrolment silently short one of five takes
  is worse than one that fails loudly.
- **A compact binary format for the wire.** Rejected. It is a third representation of the same
  samples, and `ml/` would need a reader for it to inspect what a lock actually stored. The CSV is
  about 2.9 KB, roughly 250 ms at 115200 baud, which buys nothing worth a private format.
- **Enrol at the lock and keep the recordings in flash.** Already rejected by ADR 0005: a full-chip
  erase when flashing new firmware wipes them, and the users would be split between the lock and the
  dashboard that manages them.

## Consequences

- The database holds every user's secret gesture in reproducible form. ADR 0005 already calls that as
  sensitive as the lock itself; this decision adds that the upload and the download must both be
  confidential, or keeping the recordings anywhere is pointless.
- The lock needs a credential, so the firmware image now contains a secret. Where it comes from, and
  how it is rotated or revoked when a board is lost, is not answered here and needs its own decision.
- The ESP32 needs an HTTPS client, with the root CA it already uses to verify the broker. ADR 0005's
  download needs that same client, so enrolment and rebuilding share one dependency instead of
  adding two, and neither works on a board that can only speak MQTT.
- Deleting a user has a second half. ADR 0006 says removing a user means deleting their secret
  gesture; with the recordings in the database, the lock also has to be told, or it keeps opening for
  that person until it next rebuilds.
- Enrolment needs the wand, the board and the network at the same time. Sign-in deliberately works
  with the board off (ADR 0007); enrolment cannot, so a broker outage stops new users being added
  while leaving the dashboard otherwise usable.
- About 12 KB per user against the lock's flash sets a ceiling on users per lock. Nobody has worked
  out that number, and it should be checked before the first lock is handed to more than a few
  people.
