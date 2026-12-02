/* event_queue.h on a PC, verifying the wand/events replay buffer. From firmware/esp32:
 *
 *   gcc -Wall -Wextra -Iesp32_bridge test/test_event_queue.c -o test_event_queue.exe
 *   ./test_event_queue.exe
 */
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

#include "event_queue.h"

static void test_replays_in_the_order_the_wand_produced(void)
{
  EventQueue q;
  event_queue_init(&q);

  assert(event_queue_count(&q) == 0);
  assert(event_queue_peek(&q) == NULL);

  event_queue_push(&q, "GESTURE 2", 1000);
  event_queue_push(&q, "GESTURE 0", 1100);
  event_queue_push(&q, "UNLOCK OK", 1200);
  assert(event_queue_count(&q) == 3);

  assert(strcmp(event_queue_peek(&q), "GESTURE 2") == 0);
  event_queue_pop(&q);
  assert(strcmp(event_queue_peek(&q), "GESTURE 0") == 0);
  event_queue_pop(&q);
  assert(strcmp(event_queue_peek(&q), "UNLOCK OK") == 0);
  event_queue_pop(&q);

  assert(event_queue_count(&q) == 0);
  assert(event_queue_peek(&q) == NULL);
}

static void test_drops_the_oldest_when_the_buffer_is_full(void)
{
  EventQueue q;
  event_queue_init(&q);

  char line[32];
  for (int i = 0; i < EVENT_QUEUE_CAPACITY; i++)
  {
    snprintf(line, sizeof(line), "GESTURE %d", i);
    assert(event_queue_push(&q, line, 1000) == 0);
  }
  assert(event_queue_count(&q) == EVENT_QUEUE_CAPACITY);
  assert(strcmp(event_queue_peek(&q), "GESTURE 0") == 0);

  /* One too many: the buffer stays bounded and reports that it lost the oldest event */
  assert(event_queue_push(&q, "UNLOCK OK", 1000) == 1);
  assert(event_queue_count(&q) == EVENT_QUEUE_CAPACITY);
  assert(strcmp(event_queue_peek(&q), "GESTURE 1") == 0);
}

static void test_only_replays_an_event_that_is_still_fresh(void)
{
  EventQueue q;
  event_queue_init(&q);

  event_queue_push(&q, "UNLOCK OK", 10000);

  /* Inside the window the event is still the truth, so a replay is right */
  assert(event_queue_front_expired(&q, 10000) == 0);
  assert(event_queue_front_expired(&q, 10000 + EVENT_QUEUE_MAX_AGE_MS) == 0);

  /* Past it, a replay would reach the backend too late to be trusted (ADR 0010) */
  assert(event_queue_front_expired(&q, 10000 + EVENT_QUEUE_MAX_AGE_MS + 1) == 1);

  /* Nothing queued, nothing to expire */
  event_queue_pop(&q);
  assert(event_queue_front_expired(&q, 999999) == 0);
}

static void test_a_millis_rollover_still_measures_real_elapsed_time(void)
{
  EventQueue q;
  event_queue_init(&q);

  /* millis() wraps after about 49 days: queue just before the wrap, ask just after it */
  uint32_t before_wrap = 0xFFFFFFFFU - 1000U;
  event_queue_push(&q, "GESTURE 3", before_wrap);

  assert(event_queue_front_expired(&q, before_wrap + 1000U) == 0);
  assert(event_queue_front_expired(&q, before_wrap + EVENT_QUEUE_MAX_AGE_MS + 1U) == 1);
}

static void test_truncates_a_line_too_long_to_hold(void)
{
  EventQueue q;
  event_queue_init(&q);

  char overlong[EVENT_QUEUE_LINE_SIZE + 20];
  memset(overlong, 'A', sizeof(overlong) - 1);
  overlong[sizeof(overlong) - 1] = '\0';

  event_queue_push(&q, overlong, 0);
  assert(strlen(event_queue_peek(&q)) == EVENT_QUEUE_LINE_SIZE - 1);
}

int main(void)
{
  test_replays_in_the_order_the_wand_produced();
  test_drops_the_oldest_when_the_buffer_is_full();
  test_only_replays_an_event_that_is_still_fresh();
  test_a_millis_rollover_still_measures_real_elapsed_time();
  test_truncates_a_line_too_long_to_hold();
  printf("test_event_queue: all assertions passed\n");
  return 0;
}
