/* The secret gestures the lock holds, at most one per slot, kept in flash across power cycles.
 *
 * They live in the last flash sector (sector 7, 128 KB at 0x08060000), which the linker script keeps
 * code out of. Nothing is cached in RAM, so what store_load() returns is always what flash holds. On a
 * PC, without USE_HAL_DRIVER, a RAM array stands in for the sector so test/test_store.c can run it. */
#ifndef STORE_H
#define STORE_H

#include <stddef.h>
#include <stdint.h>

#include "secret.h"

#define STORE_MAX_SLOTS 16  // secret gestures held at once; slot numbers themselves may be any int32 >= 0

/* Stores a secret gesture, replacing any its slot already had. Returns 0, or -1 if the slot is
 * negative, the description isn't unit length, STORE_MAX_SLOTS others are already held, or flash failed. */
int store_add(const secret_gesture_t *gesture);

/* Erases one slot (FORGET <slot>, #59); a slot that isn't held is no error. Returns 0, or -1 if flash failed. */
int store_erase(int32_t slot);

/* Erases every slot (before a rebuild, #62). Returns 0, or -1 if flash failed. Takes 1-2 s, with
 * interrupts still running but the CPU stalled on any flash read. */
int store_erase_all(void);

/* Copies every slot held into out, in no particular order, and returns how many. */
size_t store_load(secret_gesture_t out[STORE_MAX_SLOTS]);

#endif /* STORE_H */
