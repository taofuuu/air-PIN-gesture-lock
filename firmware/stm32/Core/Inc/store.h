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

/* Erases every slot and the stamp (before a rebuild, #62). Returns 0, or -1 if flash failed. Takes 1-2 s,
 * with interrupts still running but the CPU stalled on any flash read. */
int store_erase_all(void);

/* Copies every slot held into out, in no particular order, and returns how many. */
size_t store_load(secret_gesture_t out[STORE_MAX_SLOTS]);

/* Marks everything held as described by model, the network's version (ADR 0005). Stamp once every
 * gesture is stored: an erase clears the stamp, and nothing else can change it. Returns 0, or -1 if the
 * sector already carries another stamp or flash failed. */
int store_stamp(uint32_t model);

/* Whether the sector is stamped with model. Not stamped means the lock must rebuild before it opens. */
int store_is_stamped(uint32_t model);

/* Whether the whole sector is erased, so a rebuild can skip erasing it (and wearing it) again. */
int store_is_empty(void);

#endif /* STORE_H */
