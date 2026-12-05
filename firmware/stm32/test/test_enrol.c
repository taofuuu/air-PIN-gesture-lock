/* enrol.c on a PC, with the real link, take framing and store, and a made-up network. From firmware/stm32:
 *
 *   gcc -Wall -Wextra -Itest/stub -ICore/Inc -ICore/AI Core/Src/enrol.c Core/Src/link.c Core/Src/take.c Core/Src/store.c test/test_enrol.c -lm -o test_enrol.exe
 *   ./test_enrol.exe
 *
 * The fake describes a hold by its first sample: ax picks the description and an ay of 1 makes it junk.
 * secret_enrol accepts five tries only when they all have the same description, and calls an ax of 0 a
 * common shape. What enrol.c sends is read back by the receiver the ESP32 would run.
 */
#include <assert.h>
#include <math.h>
#include <stdio.h>
#include <string.h>

#include "enrol.h"
#include "link.h"
#include "store.h"
#include "take.h"

int secret_describe(const imu_sample_t *samples, size_t n, float description[SECRET_GESTURE_MODEL_DESCRIPTION_LENGTH])
{
  memset(description, 0, SECRET_GESTURE_MODEL_DESCRIPTION_LENGTH * sizeof(float));
  if (n == 0 || samples[0].ay == 1)
    return SECRET_UNSURE;
  float x = samples[0].ax / 4096.0f;
  description[0] = x;
  description[1] = sqrtf(1 - x * x);
  return 0;
}

secret_enrol_t secret_enrol(const float tries[SECRET_TRIES][SECRET_GESTURE_MODEL_DESCRIPTION_LENGTH],
                            float secret[SECRET_GESTURE_MODEL_DESCRIPTION_LENGTH], int *try_number)
{
  for (int t = 1; t < SECRET_TRIES; t++)
    if (tries[t][0] != tries[0][0])
    {
      *try_number = t + 1;
      return SECRET_MISMATCHED_TRY;
    }
  if (tries[0][0] == 0)
    return SECRET_COMMON_SHAPE;
  memcpy(secret, tries[0], SECRET_GESTURE_MODEL_DESCRIPTION_LENGTH * sizeof(float));
  return SECRET_ENROLLED;
}

static enrol_t e;
static char wire[65536];
static size_t wire_len;
static uint32_t clock_ms;

static uint32_t now(void)
{
  return clock_ms;
}

static void fake_tx(const uint8_t *data, size_t len)
{
  assert(wire_len + len < sizeof wire);
  memcpy(wire + wire_len, data, len);
  wire_len += len;
  wire[wire_len] = '\0';
  clock_ms += 4;  // a line takes time to cross: a six-second take over 2 s
}

static enrol_hold_t hold(int16_t ax, int16_t ay, size_t n)
{
  static imu_sample_t samples[SECRET_MAX_SAMPLES];
  for (size_t i = 0; i < n && i < SECRET_MAX_SAMPLES; i++)
    samples[i] = (imu_sample_t){ax, ay, (int16_t)i, 0, 0, 0};
  return enrol_hold(&e, samples, n);
}

/* What crossed the wire since the last call, read as the ESP32 would: the take's number, 0 if nothing
 * was sent, and its rows and first gesture sample. */
static int sent(long *rows, imu_sample_t *first)
{
  static imu_sample_t samples[SECRET_MAX_SAMPLES];
  take_rx_t rx;
  take_rx_init(&rx, samples, SECRET_MAX_SAMPLES);
  int take = 0;
  char *line = wire;
  for (char *end; (end = strchr(line, '\n')) != NULL; line = end + 1)
  {
    *end = '\0';
    take_rx_result_t r = take_rx_line(&rx, line, 0);
    if (r == TAKE_RX_RECEIVED)
    {
      take = rx.take;
      *rows = rx.rows;
      *first = samples[0];
    }
    assert(r == TAKE_RX_TAKEN || r == TAKE_RX_RECEIVED);  // never a corrupted take
  }
  wire_len = 0;
  wire[0] = '\0';
  return take;
}

/* The description held for slot, as its ax, or -99 if the slot isn't held. */
static float held(int32_t slot)
{
  secret_gesture_t all[STORE_MAX_SLOTS];
  size_t n = store_load(all);
  for (size_t i = 0; i < n; i++)
    if (all[i].slot == slot)
      return roundf(all[i].description[0] * 4096);
  return -99;
}

static void begin(int32_t slot)
{
  store_erase_all();
  link_init(fake_tx);
  wire_len = 0;
  clock_ms = 0;
  e.state = ENROL_OFF;  // each test starts afresh, even on the slot the last one used
  enrol_start(&e, slot, 0);
}

static void agree(int16_t ax)
{
  for (int t = 1; t < SECRET_TRIES; t++)
    assert(hold(ax, 0, 40) == ENROL_TAKEN);
  assert(hold(ax, 0, 40) == ENROL_AGREED);
}

static void test_five_tries_that_agree_are_sent_one_take_at_a_time_then_stored(void)
{
  begin(7);
  imu_sample_t idle = {1, 2, 3, 4, 5, 6};
  for (int i = 0; i < 7; i++)
    enrol_idle_sample(&e, &idle);  // only the last five before the press are kept
  assert(hold(100, 0, 40) == ENROL_TAKEN && e.next == 1);
  for (int t = 2; t < SECRET_TRIES; t++)
    assert(hold(100, 0, 30 + t) == ENROL_TAKEN);
  assert(hold(100, 0, 600) == ENROL_AGREED);  // six seconds, the longest
  long rows;
  imu_sample_t first;
  assert(sent(&rows, &first) == 0);  // nothing goes until the five agree, and enrol_poll sends it

  long expect_rows[SECRET_TRIES] = {TAKE_LEAD_IN + 40, 32, 33, 34, 600};
  for (int t = 1; t <= SECRET_TRIES; t++)
  {
    assert(enrol_poll(&e, now) == 0);
    assert(sent(&rows, &first) == t && rows == expect_rows[t - 1] && first.ax == 100);
    assert(enrol_poll(&e, now) == 0 && sent(&rows, &first) == 0);  // the next take waits for REC OK
    enrol_answer(&e, 7, t, 1);
  }
  assert(held(7) == -99);
  assert(enrol_poll(&e, now) == 1);  // stored once the fifth is stored by the backend too
  assert(held(7) == 100 && e.state == ENROL_OFF);
}

static void test_a_junk_short_or_long_try_is_done_again(void)
{
  begin(7);
  assert(hold(100, 1, 40) == ENROL_AGAIN);  // junk
  assert(hold(100, 0, ENROL_MIN_SAMPLES - 1) == ENROL_AGAIN);
  assert(hold(100, 0, SECRET_MAX_SAMPLES + 1) == ENROL_AGAIN);  // held past six seconds
  assert(e.next == 0);
  assert(hold(100, 0, ENROL_MIN_SAMPLES) == ENROL_TAKEN && e.next == 1);
}

static void test_a_try_unlike_the_others_is_done_again_before_anything_is_sent(void)
{
  begin(7);
  for (int t = 1; t < SECRET_TRIES; t++)
    assert(hold(t == 3 ? 999 : 100, 0, 40) == ENROL_TAKEN);
  assert(hold(100, 0, 40) == ENROL_MISMATCHED && e.next == 2);
  long rows;
  imu_sample_t first;
  assert(sent(&rows, &first) == 0);
  assert(hold(100, 0, 40) == ENROL_AGREED);  // only the third is done again

  for (int t = 1; t <= SECRET_TRIES; t++)
  {
    enrol_poll(&e, now);
    assert(sent(&rows, &first) == t && first.ax == 100);  // the third sent is the one done again
    enrol_answer(&e, 7, t, 1);
  }
  assert(enrol_poll(&e, now) == 1 && held(7) == 100);
}

static void test_a_common_shape_starts_over(void)
{
  begin(7);
  for (int t = 1; t < SECRET_TRIES; t++)
    hold(0, 0, 40);
  assert(hold(0, 0, 40) == ENROL_COMMON_SHAPE && e.next == 0);
  agree(100);
}

static void test_a_take_refused_three_times_fails_and_stores_nothing(void)
{
  begin(7);
  agree(100);
  long rows;
  imu_sample_t first;
  for (int send = 1; send <= TAKE_SENDS; send++)
  {
    assert(enrol_poll(&e, now) == 0);
    assert(sent(&rows, &first) == 1);
    enrol_answer(&e, 7, 1, 0);
  }
  assert(enrol_poll(&e, now) == -1);
  assert(e.state == ENROL_OFF && held(7) == -99);
}

static void test_stop_and_the_timeout_end_recording_but_not_sending(void)
{
  begin(7);
  hold(100, 0, 40);
  enrol_stop(&e);
  assert(e.state == ENROL_OFF);

  enrol_start(&e, 8, 1000);
  assert(e.next == 0);
  clock_ms = 1000 + ENROL_TIMEOUT_MS;
  assert(enrol_poll(&e, now) == 0);
  clock_ms++;
  assert(enrol_poll(&e, now) == -1 && e.state == ENROL_OFF);

  enrol_start(&e, 9, 0);
  agree(100);
  enrol_stop(&e);  // a cancel this late is the backend's to refuse: what was stored can't be unsent
  assert(e.state == ENROL_SENDING);
  clock_ms = 2 * ENROL_TIMEOUT_MS;
  assert(enrol_poll(&e, now) == 0);
}

static void test_no_answer_is_counted_from_the_end_of_the_take(void)
{
  begin(7);
  agree(100);
  long rows;
  imu_sample_t first;
  assert(enrol_poll(&e, now) == 0 && sent(&rows, &first) == 1);
  uint32_t end = clock_ms;  // the take took a while to cross
  clock_ms = end + TAKE_ANSWER_TIMEOUT_MS - 1;
  assert(enrol_poll(&e, now) == 0 && sent(&rows, &first) == 0);
  clock_ms = end + TAKE_ANSWER_TIMEOUT_MS;
  assert(enrol_poll(&e, now) == 0 && sent(&rows, &first) == 1);  // resent
}

static void test_the_same_enrol_again_changes_nothing(void)
{
  begin(7);
  hold(100, 0, 40);
  enrol_start(&e, 7, 0);  // MQTT at QoS 1 may deliver ENROL twice
  assert(e.state == ENROL_RECORDING && e.next == 1);
  enrol_start(&e, 8, 0);  // a new enrolment starts over
  assert(e.slot == 8 && e.next == 0);
}

int main(void)
{
  test_five_tries_that_agree_are_sent_one_take_at_a_time_then_stored();
  test_a_junk_short_or_long_try_is_done_again();
  test_a_try_unlike_the_others_is_done_again_before_anything_is_sent();
  test_a_common_shape_starts_over();
  test_a_take_refused_three_times_fails_and_stores_nothing();
  test_stop_and_the_timeout_end_recording_but_not_sending();
  test_no_answer_is_counted_from_the_end_of_the_take();
  test_the_same_enrol_again_changes_nothing();
  puts("test_enrol: all assertions passed");
  return 0;
}
