#include "rebuild.h"

#include <string.h>

#include "store.h"

#define ALL_TAKES ((1u << SECRET_TRIES) - 1u)

void rebuild_start(rebuild_t *rb)
{
  memset(rb, 0, sizeof *rb);
  rb->slot = -1;
  rb->closed = -1;
}

/* The user whose takes were arriving is complete, or will get no more. */
static void close_user(rebuild_t *rb)
{
  if (rb->slot < 0)
    return;
  secret_gesture_t g = {.slot = rb->slot};
  int try_number;
  if (rb->have != ALL_TAKES || rb->junk || secret_enrol(rb->tries, g.description, &try_number) != SECRET_ENROLLED)
    rb->lost++;  // the model reads their takes differently now: keeping going lets everyone else back in
  else if (store_add(&g) != 0)
    rb->flash_failed = 1;
  else
    rb->stored++;
  rb->closed = rb->slot;
  rb->slot = -1;
}

void rebuild_take(rebuild_t *rb, int32_t slot, int take, const imu_sample_t *samples, size_t n)
{
  if (take < 1 || take > SECRET_TRIES || slot == rb->closed)
    return;
  if (slot != rb->slot)
  {
    close_user(rb);  // the ESP32 sends one user's takes together, so the last user is done
    rb->slot = slot;
    rb->have = 0;
    rb->junk = 0;
  }
  unsigned bit = 1u << (take - 1);
  if (secret_describe(samples, n, rb->tries[take - 1]) != 0)
    rb->junk = 1;  // a resend of the same take is the same recording, so it stays junk
  rb->have |= bit;
  if (rb->have == ALL_TAKES)
    close_user(rb);
}

int rebuild_finish(rebuild_t *rb)
{
  close_user(rb);
  return rb->flash_failed ? -1 : 0;
}
