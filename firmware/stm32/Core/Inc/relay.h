/* KY-019 relay that powers the solenoid lock: one short pulse per unlock.
 *
 * Pure logic with no HAL calls, so test/test_relay.c can run it on a PC. Whatever decides to unlock
 * calls relay_open(); main.c writes relay_update() to the RELAY pin on every loop. The pulse never
 * blocks, so the IMU keeps sampling and the button keeps working while the lock is open. */
#ifndef RELAY_H
#define RELAY_H

#include <stdint.h>

#define RELAY_OPEN_MS     3000  // solenoid locks only take short pulses
#define RELAY_COOLDOWN_MS 2000  // off time after each pulse, so unlocks in a row can't overheat the coil

/* Asks for one pulse. Returns 1 if it starts, 0 if ignored because a pulse or its cooldown is
 * still running; an ignored request neither queues nor lengthens the pulse. */
int relay_open(uint32_t now_ms);

/* Whether the relay should be on now. Call it at least every few ms. */
int relay_update(uint32_t now_ms);

#endif /* RELAY_H */
