/* relay.c on a PC, with made-up unlock timings. From firmware/stm32:
 *
 *   gcc -Wall -ICore/Inc Core/Src/relay.c test/test_relay.c -o test_relay.exe
 *   ./test_relay.exe
 */
#include <assert.h>
#include <stdio.h>

#include "relay.h"

static uint32_t now = 1000;

/* Updates every 1 ms for ms milliseconds, like the main loop, and returns how many of them had the
 * relay on. */
static uint32_t run(uint32_t ms)
{
  uint32_t on = 0;
  for (uint32_t t = 0; t < ms; t++, now++)
    on += relay_update(now);
  return on;
}

/* Runs past any pulse and cooldown left by the test before, including an update at the very ms the
 * cooldown ends. */
static void settle(void)
{
  run(RELAY_OPEN_MS + RELAY_COOLDOWN_MS + 1);
}

static void test_off_until_asked(void)
{
  assert(run(10000) == 0);
}

static void test_one_pulse(void)
{
  settle();
  assert(relay_open(now));
  assert(run(RELAY_OPEN_MS) == RELAY_OPEN_MS);  // on for exactly the pulse
  assert(run(10000) == 0);                       // then off for good
}

static void test_open_while_on_is_ignored(void)
{
  settle();
  assert(relay_open(now));
  run(1000);
  assert(!relay_open(now));                            // a second unlock mid-pulse
  assert(run(RELAY_OPEN_MS) == RELAY_OPEN_MS - 1000);  // doesn't lengthen it
}

static void test_cooldown(void)
{
  settle();
  assert(relay_open(now));
  run(RELAY_OPEN_MS);
  assert(!relay_open(now));  // right after the pulse
  run(RELAY_COOLDOWN_MS - 1);
  assert(!relay_open(now));  // last ms of the cooldown
  run(1);
  assert(relay_open(now));   // cooled down
  assert(run(RELAY_OPEN_MS) == RELAY_OPEN_MS);
}

static void test_ignored_open_is_not_queued(void)
{
  settle();
  assert(relay_open(now));
  run(RELAY_OPEN_MS);
  assert(!relay_open(now));
  assert(run(10000) == 0);  // the refused request never starts later
}

static void test_late_update(void)
{
  // A main loop that stalls past the pulse and its cooldown, e.g. imu_init() recovering the bus
  settle();
  assert(relay_open(now));
  now += RELAY_OPEN_MS + RELAY_COOLDOWN_MS + 500;
  assert(!relay_update(now));  // the pulse ended while nobody looked
  assert(relay_open(now));     // and so did the cooldown
  assert(relay_update(now));
}

static void test_open_without_update_in_between(void)
{
  // relay_open() catches up on its own, without a relay_update() call since the last pulse
  settle();
  assert(relay_open(now));
  now += RELAY_OPEN_MS + RELAY_COOLDOWN_MS;
  assert(relay_open(now));
}

static void test_tick_wraps(void)
{
  settle();  // idle first, so jumping the clock leaves no deadline behind
  now = UINT32_MAX - 1000;
  assert(relay_open(now));  // pulse crosses 0
  assert(run(RELAY_OPEN_MS) == RELAY_OPEN_MS);
  assert(run(10000) == 0);
  now = UINT32_MAX - RELAY_OPEN_MS - 500;
  assert(relay_open(now));  // cooldown crosses 0
  run(RELAY_OPEN_MS);
  run(RELAY_COOLDOWN_MS - 1);
  assert(!relay_open(now));
  run(1);
  assert(relay_open(now));
}

int main(void)
{
  test_off_until_asked();
  test_one_pulse();
  test_open_while_on_is_ignored();
  test_cooldown();
  test_ignored_open_is_not_queued();
  test_late_update();
  test_open_without_update_in_between();
  test_tick_wraps();
  printf("relay: all tests passed\n");
  return 0;
}
