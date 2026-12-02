---
Status: accepted
---

# The lock reports a match by slot number

[ADR 0006](0006-one-secret-gesture-per-user.md) replaces strokes with one secret gesture per user, so
reading a gesture gives a match that credits one user, a no match, or unsure, and never a stroke ID.
Interface 4 in `STRUCTURE.md` still carries `GESTURE <id>`, which only describes the four-stroke
lock. This decides what the link carries under secret gestures, and which identifier the lock and the
dashboard share.

1. **The lock reports one of three lines.** `MATCH <slot>`, `NO MATCH` and `UNSURE`. A no match is a
   failed attempt and unsure is not (ADR 0006 and
   [ADR 0002](0002-unsure-gestures-are-never-pin-input.md)), so they stay separate lines and are
   never merged into one failure.
2. **A slot is a small plain int, and nothing on the wire knows whose it is.** The lock holds one
   secret gesture per slot and names the slot that matched. This is the rule
   [ADR 0001](0001-classifier-first-embedding-later.md) already sets for gesture IDs: a plain int,
   with no assumption about how many there are or which one is which.
3. **The dashboard owns the slot-to-user mapping and assigns the slot.** It is assigned when
   enrolment is accepted and travels with the recordings the lock downloads
   ([ADR 0005](0005-enrolment-recordings-in-the-hosted-database.md)), so the lock never invents an
   identifier and the mapping has exactly one owner.
4. **`UNLOCK OK` and `UNLOCK FAIL` keep their meaning and say nothing about who.** The relay result
   and the identity of the matched user are separate lines, so a lock built without secret gestures
   still reports unlocks exactly as it does today.
5. **`GESTURE <id>` stays until the four-stroke lock goes.** ADR 0006 keeps that lock as the baseline
   until secret gestures meet their targets, and the dashboard's live capture still reads it, so both
   vocabularies coexist until the four-stroke lock is removed.
6. **A slot is never reused.** Each lock's slots count up, and a slot freed by deleting a user is
   retired rather than handed to the next enrolment. The lock reports slots from the table it last
   downloaded, and ADR 0005's model-version check does not notice a changed mapping, because the
   model has not changed. A reused slot would then credit a new user with an old user's unlocks
   until the lock next downloads. A retired slot can only ever resolve to no user.

## Considered options

- **Share the dashboard's UUID.** Rejected. It puts 36 characters in every line and 16 bytes per user
  in the lock's flash, plus UUID parsing on the board, to carry an identifier the lock never looks
  inside. The board gains nothing it can use.
- **Report only `UNLOCK OK` and let the dashboard work out who.** Rejected. It cannot: nothing else
  reaches the dashboard at the moment the door opens. This is exactly why hardware unlocks are logged
  with no user today (`backend/app/main.py:63`), and ADR 0006 says the lock knows.
- **Let the lock assign slots and tell the dashboard.** Rejected. Two writers for one mapping, and
  the lock would have to report its whole slot table after every enrolment and every flash. ADR 0005
  already sends recordings from the database to the lock, so the identifier can ride along.
- **Reuse slots and version the mapping.** Rejected. The version would have to reach the lock, be
  stored next to the model version, and be checked on start-up, all to save slot numbers that cost
  nothing. Never reusing a slot closes the same hole with no extra message.

## Consequences

- Hardware unlocks can finally name a user. A `MATCH <slot>` immediately before `UNLOCK OK` gives the
  backend the user to put in `UnlockLog.user_id`, which is `None` for every hardware unlock today.
- `parse_wand_event` needs the three lines and a pairing rule, because a match and an unlock are two
  messages. What a `MATCH` with no unlock after it means, and what an `UNLOCK OK` with no `MATCH`
  before it means, has to be defined rather than left to whichever arrives first.
- The ESP32 forwards only lines it recognises, so `isValidProtocolLine()` in `esp32_bridge.ino` has
  to accept `MATCH <int>`, `NO MATCH` and `UNSURE` too, or the new lines never reach the backend.
- A slot number is meaningless without the database. Lose the mapping and the lock still opens for
  the same people, but no log can name them again. The mapping is worth backing up as much as the
  users table.
- Anyone who can read the UART learns which slot opened the door. That is one bit more than nothing:
  it tells an observer that two unlocks were the same person, without telling them who.
- Slot numbers only grow. A lock that has seen many enrolments and deletions has gaps in its table
  and high slot numbers, so the lock must not size anything by the highest slot.
