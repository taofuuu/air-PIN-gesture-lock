/* rebuild.c on a PC, with the real store over its RAM sector and a made-up network. From firmware/stm32:
 *
 *   gcc -Wall -Wextra -Itest/stub -ICore/Inc -ICore/AI Core/Src/rebuild.c Core/Src/store.c test/test_rebuild.c -lm -o test_rebuild.exe
 *   ./test_rebuild.exe
 *
 * The fake describes a take by its first sample: ax picks the description and an ay of 1 makes the take
 * junk. secret_enrol accepts five tries only when they all have the same description.
 */
#include <assert.h>
#include <math.h>
#include <stdio.h>
#include <string.h>

#include "rebuild.h"
#include "store.h"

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
  memcpy(secret, tries[0], SECRET_GESTURE_MODEL_DESCRIPTION_LENGTH * sizeof(float));
  return SECRET_ENROLLED;
}

static rebuild_t rb;

static void take(int32_t slot, int t, int16_t ax, int16_t ay)
{
  imu_sample_t s = {ax, ay, 0, 0, 0, 0};
  rebuild_take(&rb, slot, t, &s, 1);
}

static void user(int32_t slot, int16_t ax)
{
  for (int t = 1; t <= SECRET_TRIES; t++)
    take(slot, t, ax, 0);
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

static void test_every_user_is_stored_in_their_slot(void)
{
  store_erase_all();
  rebuild_start(&rb);
  user(4, 100);
  user(9, 200);
  assert(held(4) == 100);  // stored as soon as their fifth take is in
  user(12, 300);
  assert(rebuild_finish(&rb) == 0);
  assert(rb.stored == 3 && rb.lost == 0);
  assert(held(4) == 100 && held(9) == 200 && held(12) == 300);
}

static void test_no_users_is_a_finished_rebuild(void)
{
  store_erase_all();
  rebuild_start(&rb);
  assert(rebuild_finish(&rb) == 0 && rb.stored == 0 && rb.lost == 0);
}

static void test_a_user_the_new_model_cant_enrol_is_lost_and_the_rest_kept(void)
{
  store_erase_all();
  rebuild_start(&rb);
  user(1, 100);
  for (int t = 1; t <= SECRET_TRIES; t++)
    take(2, t, t == 3 ? 999 : 200, 0);  // one try no longer agrees with the others
  for (int t = 1; t <= SECRET_TRIES; t++)
    take(3, t, 300, t == 5);  // one try is junk now
  user(5, 500);
  assert(rebuild_finish(&rb) == 0);
  assert(rb.stored == 2 && rb.lost == 2);
  assert(held(1) == 100 && held(2) == -99 && held(3) == -99 && held(5) == 500);
}

static void test_a_user_short_of_takes_is_lost(void)
{
  store_erase_all();
  rebuild_start(&rb);
  take(1, 1, 100, 0);
  take(1, 2, 100, 0);
  user(2, 200);  // the next user starting means slot 1 gets no more
  take(3, 1, 300, 0);
  assert(rebuild_finish(&rb) == 0);  // and REBUILD DONE ends the last one
  assert(rb.stored == 1 && rb.lost == 2 && held(1) == -99 && held(2) == 200 && held(3) == -99);
}

static void test_a_resent_take_replaces_its_copy_and_counts_once(void)
{
  store_erase_all();
  rebuild_start(&rb);
  take(1, 1, 100, 0);
  take(1, 2, 777, 0);
  take(1, 2, 100, 0);  // resent after a REC FAIL: the new copy is the one used
  for (int t = 3; t <= SECRET_TRIES; t++)
    take(1, t, 100, 0);
  take(1, 5, 100, 0);  // resent after a lost REC OK, once the user was already stored
  user(2, 200);
  assert(rebuild_finish(&rb) == 0);
  assert(rb.stored == 2 && rb.lost == 0 && held(1) == 100);
}

int main(void)
{
  test_every_user_is_stored_in_their_slot();
  test_no_users_is_a_finished_rebuild();
  test_a_user_the_new_model_cant_enrol_is_lost_and_the_rest_kept();
  test_a_user_short_of_takes_is_lost();
  test_a_resent_take_replaces_its_copy_and_counts_once();
  puts("test_rebuild: all assertions passed");
  return 0;
}
