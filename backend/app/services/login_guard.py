import math
import threading
from time import monotonic

from fastapi import HTTPException, status

from app.services.security import verify_account_password

MAX_WRONG_PASSWORDS = 5
LOCKOUT_SECONDS = 15 * 60


class LoginGuard:
    """Refuse a username for 15 minutes after 5 wrong account passwords (ADR 0007, issue #39).

    shortcut: counts live in this process, so a restart clears them and several workers would each
    allow 5; move them to the database if the API ever runs more than one worker.
    """

    def __init__(self) -> None:
        # username -> (wrong tries in a row, monotonic time of the latest), oldest first
        self._wrong: dict[str, tuple[int, float]] = {}
        self._lock = threading.Lock()

    def verify(self, username: str, password: str, password_hash: str | None) -> bool:
        """Verify an account password for username; raise 429 while that username is locked out.

        A wrong password counts against the username whether or not the account exists, so a 429 on
        its own doesn't tell real usernames from made-up ones.
        """
        with self._lock:
            now = monotonic()
            self._forget_stale(now)
            wrong, _ = self._wrong.get(username, (0, now))
            if wrong >= MAX_WRONG_PASSWORDS:
                minutes = math.ceil((self._wrong[username][1] + LOCKOUT_SECONDS - now) / 60)
                raise HTTPException(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    detail=f"Too many wrong account passwords. Try again in {minutes} min.",
                )
            # Count the try before the slow bcrypt check, so parallel guesses can't all slip in.
            self._wrong.pop(username, None)
            self._wrong[username] = (wrong + 1, now)

        if password_hash is not None and verify_account_password(password, password_hash):
            with self._lock:
                self._wrong.pop(username, None)
            return True
        return False

    def _forget_stale(self, now: float) -> None:
        # Entries are kept in order of their latest wrong try, so the stale ones are at the front.
        while self._wrong:
            oldest = next(iter(self._wrong))
            if now - self._wrong[oldest][1] < LOCKOUT_SECONDS:
                return
            del self._wrong[oldest]
