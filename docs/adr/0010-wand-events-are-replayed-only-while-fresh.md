---
Status: accepted
---

# A dropped wand event is replayed only while it is still fresh

PubSubClient on the ESP32 has no QoS argument and always publishes at QoS 0, so `wand/events` is
fire and forget. The sketch used to log a line and drop it whenever the broker was unreachable, and
nothing replayed it. On the phone hotspot `firmware/esp32/README.md` recommends, that is not rare: a
missing `UNLOCK OK` or `UNLOCK FAIL` left a hole in the unlock log, and a missing `GESTURE <id>`
could make a gesture capture record a shorter sequence than the user performed. This decides what
the bridge does about it.

1. **An event the publish will not take waits in a small buffer on the ESP32 and is resent when the
   broker returns.** Eight entries, oldest dropped first when it is full. The sketch keeps
   PubSubClient; the retry lives in `firmware/esp32/esp32_bridge/event_queue.h`.
2. **A replay only goes out while the event is under five seconds old.** Past that the queued line
   is dropped, with a log line saying so.
3. **Later events queue behind a pending replay**, so the backend sees them in the order the wand
   produced them rather than newest first.
4. **A refused publish waits 500 ms before the next try.** `publish()` can return false while
   `connected()` is still true, and `loop()` would otherwise retry thousands of times a second until
   the event expired. Half a second is far inside the five-second window, so a waiting event still
   gets several tries.

The five-second window is the whole decision. A replay is a claim about something that happened in
the past, and nothing on either side of interface 5 carries the time it happened:

- `unlock_logs.created_at` is `server_default=func.now()`, the moment the backend receives the
  event. A replayed `UNLOCK OK` would be logged at the reconnect time, so the log would be wrong
  about when the door opened rather than merely incomplete.
- `GestureCaptureManager.deliver_gesture()` hands a gesture to whichever capture is active now. A
  replayed `GESTURE <id>` would be appended to a capture the user started after the outage, which
  corrupts a fresh entry instead of completing the abandoned one.

So an unbounded replay trades a known gap for a silent falsehood. Five seconds is meant to cover a
broker that drops for a moment — the MQTT retry is three seconds — and to refuse the case where a
replay would mislead. A Wi-Fi drop is a different matter: autoreconnect and then a TLS handshake can
use more than the window, in which case the event is queued and then dropped as stale. The number is
a starting guess that wants measuring on hardware, not a measured figure.

## Considered options

- **Accept the loss and only document it.** Rejected, but only just. It costs nothing and
  STRUCTURE.md already recorded the QoS 0 behaviour. It was rejected because the common failure is
  a link that returns within a second or two, which a queue recovers for the price of about forty
  lines.
- **Swap PubSubClient for a library that publishes at QoS 1** (`arduino-mqtt`, `espMqttClient`).
  Not chosen, but it is not an alternative to this decision: the two close different holes, and
  neither closes both. QoS 1 only retransmits within an established session, so a line produced
  while the client is disconnected is dropped before any packet exists — the hole this ADR closes
  and QoS 1 cannot. The other way round, `PubSubClient::publish()` returns true as soon as the TCP
  client accepts the bytes, so a line lost in a socket that dies a moment later reports success and
  never reaches the queue — a hole QoS 1 would close and this decision does not. The offline hole is
  the one #54 was filed about and the one a phone hotspot causes, so it goes first. The swap stays
  open, at the price of a new dependency and a hardware and TLS re-test.
- **Replay everything on reconnect, however old.** Rejected for the two reasons above: it
  mis-timestamps unlock events and feeds stale gestures into a live capture.
- **Carry the event time on the wire and let the backend place a replay correctly.** Rejected for
  now. It is the only option that makes an old replay honest, but it widens interfaces 4 and 5,
  needs a clock the STM32 does not have, and needs the backend to accept a caller-supplied time for
  a log row. Worth reopening if the unlock log ever has to be an audit record.
- **Queue on the STM32 instead.** Rejected. The STM32 cannot see whether the broker is reachable,
  so it would have to be told, which means a new line in interface 4 to do what the ESP32 already
  knows.

## Consequences

- The unlock log is a record of what reached the backend, not of what the door did. A long outage
  still loses its events, and nothing in the dashboard distinguishes that from a quiet period.
  STRUCTURE.md interface 5 says so plainly.
- An unlock event can now reach the backend a few seconds after it happened, so `created_at` is no
  longer exactly the event time even on the happy path. Within five seconds nothing in the product
  reads it finely enough to care, but a future audit feature cannot assume it.
- A capture interrupted by an outage can complete from the queue, which is the point. It can also
  complete *partly* — some strokes replayed, later ones past the window — and the user has no way to
  tell that apart from a capture that simply went wrong. They repeat it; the lock is unchanged.
- A line lost inside a socket that dies just after `publish()` accepted its bytes is still lost, and
  still reported as sent, because PubSubClient cannot tell the difference. The queue never sees it.
  Only a QoS 1 library closes that, and this decision does not.
- The five-second window can be shorter than a Wi-Fi reconnect, so #54's own hardware check — drop
  the Wi-Fi during a gesture, restore it — may still show the replay dropped as stale. The queue
  reliably helps a broker-only blip. Whether the window should be raised is a question for that
  hardware check rather than for this ADR.
- Eight entries is a guess at the longest burst worth keeping, not a measured number. One gesture is
  one line, so it holds a full four-stroke PIN with room over.
- The replay buffer is the only part of the sketch with a PC test
  (`firmware/esp32/test/test_event_queue.c`). Everything around it — the publish, the reconnect, the
  interaction with `mqttClient.loop()` — is still only checked on hardware.
