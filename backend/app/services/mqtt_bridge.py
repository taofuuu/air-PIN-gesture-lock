import asyncio
from datetime import datetime, timezone
import logging
import ssl
import time
from typing import Any, Callable

import paho.mqtt.client as mqtt

from app.config import Settings
from app.services.ws_hub import WebSocketHub

logger = logging.getLogger(__name__)

# ADR 0010's replay window: a delayed UNLOCK can still be this far behind the MATCH it follows.
MATCH_PAIRING_SECONDS = 5.0

# How the lock says an enrolment hold went (interface 4: TRY <slot> <word> <1-5>)
TRY_WORDS = {
    "TAKEN": "taken",
    "AGAIN": "again",
    "REDO": "redo",
    "COMMON": "common",
    "AGREED": "agreed",
    "FAILED": "failed",  # the enrolment ended with nothing stored
}


def parse_wand_event(payload: str) -> dict[str, Any] | None:
    """Parse one line from STM32/ESP32 per STRUCTURE.md interface 4.

    Supported payloads:
      - UNLOCK OK
      - UNLOCK FAIL
      - MATCH <slot>, NO MATCH, UNSURE   (secret gestures, ADR 0008)
      - TRY <slot> TAKEN|AGAIN|REDO|COMMON|AGREED|FAILED <1-5>   (how an enrolment went)
    """
    text = payload.strip()
    if not text:
        return None

    now_iso = datetime.now(timezone.utc).isoformat()
    parts = text.split()

    if (
        len(parts) == 4
        and parts[0] == "TRY"
        and parts[1].isascii()
        and parts[1].isdigit()
        and parts[2] in TRY_WORDS
        and parts[3] in ("1", "2", "3", "4", "5")
    ):
        return {
            "type": "enrolment_try",
            "slot": int(parts[1]),
            "result": TRY_WORDS[parts[2]],
            "try": int(parts[3]),
            "timestamp": now_iso,
        }

    if len(parts) == 2 and parts[0] == "MATCH" and parts[1].isascii() and parts[1].isdigit():
        return {"type": "match", "slot": int(parts[1]), "timestamp": now_iso}

    if text == "NO MATCH":  # a failed attempt, logged like a refused unlock (ADR 0006)
        return {
            "type": "unlock_event",
            "event_type": "UNLOCK_FAIL",
            "source": "HARDWARE",
            "success": False,
            "no_match": True,
            "timestamp": now_iso,
        }

    if text == "UNSURE":  # not an attempt, so never logged; parsed only so it ends a pending MATCH
        return {"type": "unsure", "timestamp": now_iso}

    if text == "REBUILD DONE":  # lock finished rebuilding flash from the downloaded recordings
        return {"type": "rebuild_done", "timestamp": now_iso}

    if text == "UNLOCK OK":
        return {
            "type": "unlock_event",
            "event_type": "UNLOCK_OK",
            "source": "HARDWARE",
            "success": True,
            "timestamp": now_iso,
        }

    if text == "UNLOCK FAIL":
        return {
            "type": "unlock_event",
            "event_type": "UNLOCK_FAIL",
            "source": "HARDWARE",
            "success": False,
            "timestamp": now_iso,
        }

    logger.warning("Ignoring unknown wand event payload: %r", payload)
    return None


def parse_device_status(payload: str) -> dict[str, Any] | None:
    """Parse wand/status payload ('online' | 'offline')."""
    normalized = payload.strip().lower()
    if normalized not in ("online", "offline"):
        return None
    return {
        "type": "device_status",
        "device_online": normalized == "online",
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }


class MqttBridgeService:
    """Background paho-mqtt subscriber/publisher bridged to FastAPI's WebSocketHub."""

    def __init__(
        self,
        settings: Settings,
        ws_hub: WebSocketHub,
        on_parsed_event: Callable[[dict[str, Any]], None] | None = None,
        retired_slots: Callable[[], list[int]] | None = None,
    ) -> None:
        self._settings = settings
        self._ws_hub = ws_hub
        self._on_parsed_event = on_parsed_event
        self._retired_slots = retired_slots
        self._loop: asyncio.AbstractEventLoop | None = None
        self._client: mqtt.Client | None = None
        self._pending_match: tuple[int, float] | None = None

    def start(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop
        if not self._settings.mqtt_enabled or not self._settings.mqtt_host:
            logger.info("MQTT bridge disabled by configuration")
            return

        client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
        if self._settings.mqtt_username:
            client.username_pw_set(self._settings.mqtt_username, self._settings.mqtt_password)
        if self._settings.mqtt_use_tls:
            client.tls_set(tls_version=ssl.PROTOCOL_TLS_CLIENT)

        client.on_connect = self._on_connect
        client.on_message = self._on_message
        client.on_disconnect = self._on_disconnect

        try:
            client.connect_async(self._settings.mqtt_host, self._settings.mqtt_port, keepalive=60)
            client.loop_start()
            self._client = client
            logger.info(
                "MQTT bridge connecting to %s:%s (tls=%s)",
                self._settings.mqtt_host,
                self._settings.mqtt_port,
                self._settings.mqtt_use_tls,
            )
        except Exception as exc:
            logger.warning("Failed to start MQTT bridge: %s", exc)

    def stop(self) -> None:
        if self._client is not None:
            try:
                self._client.loop_stop()
                self._client.disconnect()
            except Exception as exc:
                logger.warning("Error stopping MQTT bridge: %s", exc)
            finally:
                self._client = None

    @property
    def is_connected(self) -> bool:
        return self._client is not None and self._client.is_connected()

    def publish_command(self, command: str) -> bool:
        if self._client is None or not self._client.is_connected():
            return False
        if command == "OPEN":
            self._pending_match = None  # the UNLOCK OK an OPEN causes must not credit an earlier MATCH
        info = self._client.publish(self._settings.mqtt_topic_cmd, payload=command, qos=1)
        return info.rc == mqtt.MQTT_ERR_SUCCESS

    def publish_retired_slots(self) -> None:
        """Republish every retired slot on wand/retired; a lost publish is repeated on reconnect."""
        if self._client is not None and self._client.is_connected():
            self._publish_retired(self._client)

    def _publish_retired(self, client: mqtt.Client) -> None:
        try:
            slots = self._retired_slots() if self._retired_slots is not None else []
        except Exception as exc:
            logger.warning("Could not read retired slots: %s", exc)
            return
        if slots:  # an empty retained message would delete the retained list (ADR 0012)
            client.publish(
                self._settings.mqtt_topic_retired, payload=" ".join(map(str, slots)), qos=1, retain=True
            )

    def handle_incoming_message(self, topic: str, payload: str) -> dict[str, Any] | None:
        """Parse an incoming MQTT message and broadcast it to connected WebSocket clients."""
        event: dict[str, Any] | None = None
        if topic == self._settings.mqtt_topic_events:
            event = parse_wand_event(payload)
            if event is None:
                self._pending_match = None  # a MATCH names the user on the very next line, even one we can't read
            else:
                self._pair_match(event)
        elif topic == self._settings.mqtt_topic_status:
            event = parse_device_status(payload)

        if event is None:
            return None

        if self._on_parsed_event is not None:
            try:
                self._on_parsed_event(event)
            except Exception as exc:
                logger.warning("Error in MQTT event callback: %s", exc)

        if self._loop is not None and self._loop.is_running():
            # match, unsure and rebuild_done are internal signals; lock_rebuilt is broadcast separately, and
            # enrolment_try only goes to the user enrolling (create_app)
            if event.get("type") not in ("match", "unsure", "rebuild_done", "enrolment_try"):
                asyncio.run_coroutine_threadsafe(self._ws_hub.broadcast(event), self._loop)
        return event

    def _pair_match(self, event: dict[str, Any]) -> None:
        """STRUCTURE.md interface 4: a MATCH names the user on the very next line, if that is an unlock within the window."""
        pending, self._pending_match = self._pending_match, None
        if event["type"] == "match":
            self._pending_match = (event["slot"], time.monotonic())
        elif (
            pending is not None
            and event["type"] == "unlock_event"
            and not event.get("no_match")
            and time.monotonic() - pending[1] <= MATCH_PAIRING_SECONDS
        ):
            event["matched_slot"] = pending[0]

    def _on_connect(self, client, _userdata, _flags, reason_code, _properties) -> None:
        if str(reason_code) == "Success":
            client.subscribe(self._settings.mqtt_topic_events, qos=1)
            client.subscribe(self._settings.mqtt_topic_status, qos=1)
            self._publish_retired(client)
            logger.info(
                "MQTT connected and subscribed to %s, %s",
                self._settings.mqtt_topic_events,
                self._settings.mqtt_topic_status,
            )
        else:
            logger.warning("MQTT connection rejected: %s", reason_code)

    def _on_disconnect(self, _client, _userdata, _disconnect_flags, reason_code, _properties) -> None:
        logger.info("MQTT disconnected: %s", reason_code)

    def _on_message(self, _client, _userdata, msg: mqtt.MQTTMessage) -> None:
        try:
            payload = msg.payload.decode("utf-8", errors="replace")
        except Exception:
            return
        self.handle_incoming_message(msg.topic, payload)
