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
3. **Recordings travel on their own MQTT topic, one recording per message**, not on interface 4. A
   recording is about 2.5 KB; interface 4's other messages are a dozen characters, and one text line
   per message is the wrong shape for samples.
4. **The lock fetches with a credential of its own, never a user session.** Rebuilding covers every
   slot, so the download reads every user's secret. No user may be able to ask for that.
5. **A recording is never shown back.** Not to its owner, not to an admin, not in an API response.
   ADR 0005 already says a recording is the secret itself: whoever sees one knows what to perform.

## Considered options

- **Reuse `/ws/gestures` and interface 4.** Rejected. That path carries one integer per gesture.
  Samples are three orders of magnitude larger, and widening a protocol built for short lines to
  carry kilobytes costs more than a second topic.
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
- Deleting a user has a second half. ADR 0006 says removing a user means deleting their secret
  gesture; with the recordings in the database, the lock also has to be told, or it keeps opening for
  that person until it next rebuilds.
- Enrolment needs the wand, the board and the network at the same time. Sign-in deliberately works
  with the board off (ADR 0007); enrolment cannot, so a broker outage stops new users being added
  while leaving the dashboard otherwise usable.
- About 12 KB per user against the lock's flash sets a ceiling on users per lock. Nobody has worked
  out that number, and it should be checked before the first lock is handed to more than a few
  people.
