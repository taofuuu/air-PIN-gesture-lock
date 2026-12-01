#include "relay.h"

static enum { IDLE, PULSE, COOLDOWN } state;
static uint32_t ends_at;  // when the current pulse or cooldown is over

int relay_open(uint32_t now_ms)
{
  relay_update(now_ms);  // a pulse or cooldown that ran out since the last update no longer counts
  if (state != IDLE)
    return 0;
  state = PULSE;
  ends_at = now_ms + RELAY_OPEN_MS;
  return 1;
}

int relay_update(uint32_t now_ms)
{
  // Signed differences keep working when the tick counter wraps around
  if (state == PULSE && (int32_t)(now_ms - ends_at) >= 0)
  {
    state = COOLDOWN;
    ends_at += RELAY_COOLDOWN_MS;  // from the pulse's end, so a late update can't stretch it
  }
  if (state == COOLDOWN && (int32_t)(now_ms - ends_at) >= 0)
    state = IDLE;
  return state == PULSE;
}
