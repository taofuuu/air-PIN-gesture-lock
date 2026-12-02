---
Status: accepted
---

# Signing in to the dashboard uses a typed account password

The dashboard used to sign a user in by reading a sequence of strokes from the wand and comparing it
against a stored hash: the same kind of secret as the four-stroke lock's PIN, performed in the air
instead of typed. [ADR 0006](0006-one-secret-gesture-per-user.md) removes strokes and the PIN once
secret gestures work on the board, and reading a secret gesture gives a match, a no match or unsure,
never a stroke ID. From then on the dashboard's sign-in has nothing to read. Signing in is therefore
a typed **account password**, held in the dashboard's database and separate from anything the wand
produces.

1. **The account password is the only thing that signs a user in.** At least 8 characters, stored as
   salted bcrypt over a SHA-256 pre-hash, never returned by the API. The wand takes no part, so
   signing in needs neither the wand in hand nor the board online.
2. **A user's account password and their secret gesture are separate secrets.** Neither is derived
   from the other, neither is stored with the other, and changing one does not change the other.
   Knowing one gives nothing about the other.
3. **The lock decides who may open the door, not a dashboard session.** The lock reads secret
   gestures against what it holds in its own flash (ADR 0006). Nothing in the link protocol carries
   an account password or a PIN to the lock, and this decision adds nothing.
4. **A PIN the dashboard stores for a user is not the door's secret.** Until something carries it to
   the lock, it is data the dashboard keeps, and the dashboard must not tell a user that saving it
   has set what opens the door.
5. **Remote unlock is worth exactly as much as the account password.** Any valid session can ask the
   lock to open, so limiting sign-in guesses is part of the lock's security, not a web nicety.

## Considered options

- **Perform a secret gesture at the wand and let the lock report which user matched.** Rejected.
  ADR 0006 says the lock checks what was performed, not who, so a match credits a user without
  proving that user is the one holding the wand: anyone who knows a secret gesture would sign in as
  its owner, read that user's unlock history and open the door remotely. It also spends a door
  secret on a website, and every sign-in would need the wand free and the board online.
- **Keep the stroke classifier on the board for dashboard sign-in only.** Rejected. It puts two
  networks on the STM32 for a path that has nothing to do with opening the door, and ADR 0006
  removes the four-stroke lock once secret gestures work, so the flash it costs and the retraining
  it needs would serve the website alone.
- **A typed account password (this decision).** The wand stops being a credential. In exchange the
  door becomes reachable by anyone who learns a password, which is what the consequences are about.

## Consequences

- The wand no longer guards the dashboard, and the dashboard can open the door. A username and a
  password typed from anywhere now do what used to need the wand in hand. Limiting guesses at
  sign-in is the only thing left between a guessed password and an open door, so it stops being
  optional.
- Signing in works while the board is off, which is what makes enrolment and the logs usable. The
  same property means an attacker never has to be in the room.
- Two secrets per user instead of one. A leak of the enrolment recordings still gives away every
  secret gesture ([ADR 0005](0005-enrolment-recordings-in-the-hosted-database.md)), but no longer
  the accounts; a leak of the stored hashes no longer tells anyone what to perform at the door.
- The accounts are worth only as much as the rules for creating one. A length rule on the password
  is not such a rule: while anyone may register and pick their own role, it is a lock fitted to a
  door that stands open.
- Who may hold an account and who may open the door are now separate questions. A user with no
  secret gesture can still unlock remotely from the dashboard, and someone whose secret gesture the
  lock holds need not have an account at all. Whether the two sets must match is left open; ADR 0005
  assumes they do, because it keeps each user's enrolment recordings with that user.
- A per-user PIN in the dashboard's database is a PIN, and ADR 0006 removes the PIN from the lock.
  It earns its place while the four-stroke lock is the baseline, and it has to go the way the PIN
  goes, or become whatever carries enrolment to the lock.
- Interface 4 no longer has to carry stroke IDs for the dashboard's sake. What replaces
  `GESTURE <id>` under secret gestures, and which user ID the lock and the dashboard share, is
  settled on the lock's needs alone.
- Changing an account password has to end that user's other sessions. It is the only move a user
  has after a password leaks, and with remote unlock behind it, a session that outlives the
  password is a key that outlives the lock.
- "Account password" is a new term: the typed secret that signs a user in to the dashboard. It is
  never a secret gesture and never the PIN, and `GLOSSARY.md` needs the entry.
