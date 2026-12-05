from datetime import datetime, timezone
import threading
from typing import Any, Callable, Literal

DoorState = Literal["locked", "unlocked"]


class LockStateTracker:
    """Thread-safe tracker for ESP32 connectivity and physical door lock state."""

    def __init__(
        self,
        unlock_duration_seconds: float = 5.0,
        on_state_change: Callable[[dict[str, Any]], None] | None = None,
    ) -> None:
        self._lock = threading.Lock()
        self._device_online: bool = False
        self._door_state: DoorState = "locked"
        self._last_updated: datetime = datetime.now(timezone.utc)
        self._unlock_duration_seconds = unlock_duration_seconds
        self._on_state_change = on_state_change
        self._relock_timer: threading.Timer | None = None
        self._pending_rebuild_slots: set[int] = set()

    def set_on_state_change(self, callback: Callable[[dict[str, Any]], None] | None) -> None:
        with self._lock:
            self._on_state_change = callback

    def set_device_online(self, online: bool) -> dict[str, Any]:
        with self._lock:
            self._device_online = online
            self._last_updated = datetime.now(timezone.utc)
            return self._snapshot_locked()

    def mark_unlocked(self) -> dict[str, Any]:
        with self._lock:
            self._door_state = "unlocked"
            self._last_updated = datetime.now(timezone.utc)
            if self._relock_timer is not None:
                self._relock_timer.cancel()
                self._relock_timer = None
            if self._unlock_duration_seconds > 0:
                timer = threading.Timer(self._unlock_duration_seconds, self._auto_relock)
                timer.daemon = True
                timer.start()
                self._relock_timer = timer
            return self._snapshot_locked()

    def mark_locked(self) -> dict[str, Any]:
        with self._lock:
            if self._relock_timer is not None:
                self._relock_timer.cancel()
                self._relock_timer = None
            self._door_state = "locked"
            self._last_updated = datetime.now(timezone.utc)
            return self._snapshot_locked()

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return self._snapshot_locked()

    def note_rebuild_download(self, slots: list[int]) -> None:
        """Remember which slots were sent to the lock until REBUILD DONE confirms the rebuild."""
        with self._lock:
            self._pending_rebuild_slots = set(slots)

    def discard_pending_rebuild_slot(self, slot: int) -> None:
        """Drop a slot if one of its takes is replaced after a rebuild download began."""
        with self._lock:
            self._pending_rebuild_slots.discard(slot)

    def take_pending_rebuild_slots(self) -> list[int]:
        """Pop the slots from the latest rebuild download when REBUILD DONE arrives."""
        with self._lock:
            slots = sorted(self._pending_rebuild_slots)
            self._pending_rebuild_slots.clear()
            return slots

    def stop(self) -> None:
        with self._lock:
            if self._relock_timer is not None:
                self._relock_timer.cancel()
                self._relock_timer = None

    def _auto_relock(self) -> None:
        with self._lock:
            self._door_state = "locked"
            self._last_updated = datetime.now(timezone.utc)
            self._relock_timer = None
            state = self._snapshot_locked()
            callback = self._on_state_change
        if callback is not None:
            callback(state)

    def _snapshot_locked(self) -> dict[str, Any]:
        return {
            "device_online": self._device_online,
            "door_state": self._door_state,
            "last_updated": self._last_updated,
        }
