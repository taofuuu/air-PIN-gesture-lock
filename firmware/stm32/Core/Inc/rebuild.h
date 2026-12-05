/* Rebuilding the secret gestures from the dashboard's enrolment recordings (ADR 0005), after the model
 * changed or flash lost them.
 *
 * The ESP32 sends every enrolled user's five takes, one user after another. Each take is described as
 * it arrives, so only one take's samples are ever held; once a user has all five, they are enrolled
 * the way the board enrols anyone (secret_enrol) and stored in their slot.
 *
 * No HAL calls, so test/test_rebuild.c runs it on a PC. main.c erases the store first, then calls these
 * and stamps the store once rebuild_finish() succeeds. */
#ifndef REBUILD_H
#define REBUILD_H

#include <stddef.h>
#include <stdint.h>

#include "imu.h"
#include "secret.h"

typedef struct
{
  int32_t slot;    // the user whose takes are arriving, or -1 before the first
  int32_t closed;  // the user last closed, or -1: a take of theirs now is a resend after a lost REC OK
  unsigned have;   // bit t-1 set once take t is described
  int junk;        // one of this user's takes is junk under this model
  float tries[SECRET_TRIES][SECRET_GESTURE_MODEL_DESCRIPTION_LENGTH];
  size_t stored;   // users rebuilt and stored
  size_t lost;     // users that could not be rebuilt under this model: they must enrol again
  int flash_failed;
} rebuild_t;

void rebuild_start(rebuild_t *rb);

/* One received take, its gesture rows only. A take sent again replaces the earlier copy. */
void rebuild_take(rebuild_t *rb, int32_t slot, int take, const imu_sample_t *samples, size_t n);

/* REBUILD DONE: a user still short of takes is lost. Returns 0 if the store may be stamped, or -1 if
 * flash failed, so what is stored can't be trusted and the rebuild must run again. */
int rebuild_finish(rebuild_t *rb);

#endif /* REBUILD_H */
