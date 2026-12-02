---
Status: proposed
---

# Dashboard sign-in uses a typed web password, separate from the wand

Users sign in to the web dashboard with a username and a typed password (at least 8 characters,
SHA-256 pre-hashed and salted with `bcrypt`), separate from the gesture performed on the physical
wand to open the lock. This answers question 1 of #42.

Once [ADR 0006](0006-one-secret-gesture-per-user.md) replaces the four-stroke classifier with one
secret gesture per user, the wand no longer streams stroke IDs (`GESTURE <id>`). Separating the web
account password from the wand keeps dashboard sign-in working independently of whichever gesture
model runs on the STM32, and lets users sign in to view logs or manage their account without holding
the wand.

## Considered options

- **Sign in with the user's secret gesture at the wand.** Rejected. Signing in would always require
  being physically at the wand, so remote access and remote unlock from the dashboard would not work
  away from the door. Anyone who learned a user's lock gesture would also gain full access to their
  dashboard account.
- **Keep the four-stroke classifier on the STM32 alongside the secret-gesture model solely for
  dashboard sign-in.** Rejected. Running two networks on the STM32 wastes flash and RAM and keeps a
  stroke-based protocol alive only for web login.

## Consequences

- **The physical wand no longer guards remote unlock.** Any signed-in session (username + 8-character
  web password) can call `POST /api/lock/unlock` from anywhere to open the door. There is no second
  factor at the door for remote unlock, so brute-force rate limiting (#39) and restricting admin
  registration (#34) directly protect physical access.
- **Changing a web password revokes all other active sessions** for that account so a copied session
  token cannot continue unlocking the door.
- **Wand capture requires a signed-in session.** `POST /api/gesture-capture` is no longer anonymous
  and binds the live capture to the signed-in user/session, stopping automatically on logout or
  account deletion.
- **Existing pre-change dashboard accounts cannot sign in** because `users.password_hash` previously
  stored a hashed gesture sequence rather than a typed password; deploying this change requires
  clearing `users` and re-registering accounts.
- **Wand gesture PINs stored in `user_lock_pins` are not yet enforced by the lock.** Until the link
  protocol for syncing or verifying lock credentials is settled under #42 and wired on the board
  under #41, the STM32 continues to unlock on any confident gesture (`UNLOCK_ON_ANY_GESTURE` in
  `main.c`).
