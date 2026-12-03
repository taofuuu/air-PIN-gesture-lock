---
Status: accepted
---

# The lock forgets a deleted user from a retained list of retired slots

[ADR 0006](0006-one-secret-gesture-per-user.md) says removing a user means deleting their secret
gesture. With the enrolment recordings in the hosted database
([ADR 0005](0005-enrolment-recordings-in-the-hosted-database.md)), deleting the user there is only
half of it: the lock keeps the description it built in its own flash and keeps opening for that
person until it next rebuilds, which only happens when the model version changes.
[ADR 0008](0008-lock-reports-a-match-by-slot-number.md) retires the deleted user's slot, so a later
`MATCH` for it credits nobody. That fixes the log, not the door. This decides how the lock is told.

1. **The backend publishes every retired slot on `wand/retired`, retained, at QoS 1.** The payload is
   the slot numbers separated by spaces, such as `4 9 12`, and the whole list is published again each
   time a slot is retired and whenever the backend connects to the broker. With no retired slots it
   publishes nothing.
2. **The ESP32 subscribes to `wand/retired` next to `wand/cmd` and sends `FORGET <slot>` on
   interface 4 for each number in the list.** The broker hands a retained message to every new
   subscription, and the ESP32 subscribes on every reconnect, so a lock that was offline when the
   user was deleted catches up as soon as it is back, with no request of its own.
3. **The STM32 erases that slot's description from flash on `FORGET <slot>`, and ignores a slot it
   does not hold.** Forgetting is idempotent, so receiving the whole list on every reconnect costs
   nothing.
4. **The user's enrolment recordings are deleted with the user, at once.** The lock forgets by slot
   number and never needs the recordings to do it, so keeping a secret gesture in reproducible form
   until the lock confirms gains nothing. Only the retired slot stays, as ADR 0008 already requires.
5. **Everything that removes a secret gesture retires its slot and republishes the list**: an admin
   deleting a user, a user deleting their own account, and a user dropping their secret gesture to
   enrol a new one, which gets a new slot because slots are never reused.

## Considered options

- **`FORGET <slot>` on `wand/cmd`.** Rejected on its own. `wand/cmd` is not retained, so a lock that
  is offline at that moment never hears it, and it must not be retained, because a stored `OPEN`
  would unlock the door on every reconnect. It would need a second path to catch up, which a retained
  topic of its own makes unnecessary.
- **A persistent MQTT session, so the broker queues `wand/cmd` while the lock is offline.** Rejected:
  it would queue `OPEN` too, and open the door on reconnect for a request made long before.
- **Force a rebuild by bumping a version the lock checks.** Rejected. ADR 0008 already turned down
  versioning the slot table, and a rebuild moves every user's recordings across both hops to remove
  one, while the lock opens for nobody.
- **Have the ESP32 ask the backend for the retired slots over HTTPS on reconnect.** Rejected. It is a
  second mechanism beside the live message, and it ties forgetting to the HTTPS client and the device
  token ([ADR 0011](0011-the-lock-holds-one-random-device-token.md)), which forgetting otherwise does
  not need.
- **Publish the live slots instead, and have the lock drop the rest.** Rejected. The STM32 would have
  to hold the whole list before dropping anything, and a list longer than one interface 4 line needs
  framing of its own. Its one advantage is failing closed: a damaged list would forget too many users
  rather than too few. A lost message forgets nobody under either design, so that advantage covers
  only a corrupted list, which the transport already guards against.
- **Keep the recordings until the lock confirms it forgot.** Rejected. Confirming needs a new line
  back from the lock and a pending state per user, all to keep a secret longer than necessary.

## Consequences

- An online lock forgets a deleted user within moments; an offline one keeps opening for them until
  it reconnects. Reading gestures offline (ADR 0005) makes that window unavoidable.
- `FORGET` is not acknowledged on interface 4. If the STM32 is restarting at that moment the line is
  lost until the ESP32 next reconnects, and the dashboard cannot tell whether the lock has forgotten.
- The list only grows, because slots only grow (ADR 0008). The ESP32's `onMqttMessage` copies a
  message into 64 bytes, so it has to read `wand/retired` from the payload directly, and
  PubSubClient's default 256-byte packet buffer holds roughly 60 three-digit slots before
  `setBufferSize` has to grow.
- Anyone who can publish to the broker can publish a forged list and make the lock forget users.
  That is less than they can already do with `OPEN` on `wand/cmd`, but where the broker supports
  access rules, only the backend should be allowed to publish either topic.
- An empty retained message deletes the retained one in MQTT, which is why the backend never
  publishes an empty list.
- A rebuild replaces the lock's whole slot table with what it downloads instead of merging into it,
  so a forgotten slot cannot return through a rebuild; its recordings are gone already.
