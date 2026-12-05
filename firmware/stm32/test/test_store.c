/* store.c on a PC, over a RAM stand-in for its flash sector that, like flash, only ever clears bits
 * until the sector is erased. From firmware/stm32:
 *
 *   gcc -Wall -Itest/stub -ICore/Inc -ICore/AI -ICore/Src test/test_store.c -lm -o test_store.exe
 *   ./test_store.exe
 *
 * store.c is included, not linked, so a test can plant records in the sector as a power loss leaves them.
 */
#include <assert.h>
#include <math.h>
#include <stdio.h>

#include "store.c"

/* A made-up unit-length description that holds first, an integer below 4096, exactly. */
static secret_gesture_t made_up(int32_t slot, float first)
{
  float x = first / 4096;
  return (secret_gesture_t){slot, {x, sqrtf(1 - x * x)}};
}

static int add(int32_t slot, float first)
{
  secret_gesture_t g = made_up(slot, first);
  return store_add(&g);
}

/* The first held for slot, or -99 if none. */
static float held(int32_t slot)
{
  secret_gesture_t all[STORE_MAX_SLOTS];
  size_t n = store_load(all);
  float found = -99;
  for (size_t i = 0; i < n; i++)
    if (all[i].slot == slot)
    {
      assert(found == -99);  // never two for one slot
      found = all[i].description[0] * 4096;
    }
  return found;
}

static void test_added_gestures_are_held(void)
{
  assert(store_erase_all() == 0);
  secret_gesture_t all[STORE_MAX_SLOTS];
  assert(store_load(all) == 0);
  assert(add(0, 1) == 0);
  assert(add(41, 2) == 0);
  assert(store_load(all) == 2 && held(0) == 1 && held(41) == 2);
}

static void test_adding_a_held_slot_replaces_it(void)
{
  store_erase_all();
  add(7, 1);
  add(7, 2);
  secret_gesture_t all[STORE_MAX_SLOTS];
  assert(store_load(all) == 1 && held(7) == 2);
}

static void test_erasing_one_slot_leaves_the_others(void)
{
  store_erase_all();
  for (int32_t slot = 0; slot < 3; slot++)
    add(slot, slot);
  assert(store_erase(1) == 0);
  assert(store_erase(9) == 0);  // not held
  assert(held(0) == 0 && held(1) == -99 && held(2) == 2);
  add(1, 5);  // the dashboard never reuses a slot, but a rebuild re-adds it
  assert(held(1) == 5);
}

static void test_erase_all_holds_nothing(void)
{
  add(3, 1);
  assert(store_erase_all() == 0);
  secret_gesture_t all[STORE_MAX_SLOTS];
  assert(store_load(all) == 0);
}

static void test_no_more_than_the_maximum_are_held(void)
{
  store_erase_all();
  for (int32_t slot = 0; slot < STORE_MAX_SLOTS; slot++)
    assert(add(slot * 1000, slot) == 0);
  assert(add(5, 1) == -1);
  assert(add(2000, 9) == 0);  // replacing still works when full
  assert(held(2000) == 9 && held(5) == -99);
}

static void test_a_negative_slot_is_refused(void)
{
  store_erase_all();
  assert(add(-1, 1) == -1);
}

static void test_the_sector_filling_up_keeps_what_is_held(void)
{
  store_erase_all();
  add(100, 3);
  for (int i = 0; i < 3000; i++)  // several sectors' worth of replacing
    assert(add(i % 5, i) == 0);
  assert(held(100) == 3);
  for (int32_t slot = 0; slot < 5; slot++)
    assert(held(slot) == 2995 + slot);
}

static void test_a_replace_cut_short_holds_the_slot_once(void)
{
  store_erase_all();
  for (int32_t slot = 0; slot < STORE_MAX_SLOTS - 1; slot++)
    add(slot, 1);
  add(100, 1);
  record_t *later = free_record();  // power lost after writing slot 100's new record, before erasing the old
  *later = (record_t){0xffffffffu, made_up(100, 2)};
  secret_gesture_t all[STORE_MAX_SLOTS];
  assert(store_load(all) == STORE_MAX_SLOTS && held(100) == 2);
  assert(add(200, 1) == -1);  // 16 distinct slots, not 17
}

static void test_leftover_bytes_are_not_held(void)
{
  store_erase_all();
  records[FIRST] = (record_t){0xffffffffu, {3, {1000, 1000}}};  // not unit length
  records[FIRST + 1] = (record_t){0xffffffffu, {4, {NAN}}};
  secret_gesture_t all[STORE_MAX_SLOTS];
  assert(store_load(all) == 0);
  secret_gesture_t too_long = {5, {2}};
  assert(store_add(&too_long) == -1);
}

static void test_a_stamp_marks_the_model_until_an_erase(void)
{
  store_erase_all();
  assert(store_is_empty() && !store_is_stamped(7));
  add(3, 1);
  assert(!store_is_empty() && !store_is_stamped(7));
  assert(store_stamp(7) == 0 && store_is_stamped(7) && !store_is_stamped(8));
  assert(store_stamp(7) == 0);   // stamping again with the same model is no change
  assert(store_stamp(8) == -1);  // another model needs an erase first, which is a rebuild
  assert(store_is_stamped(7));
  store_erase(3);
  assert(store_is_stamped(7));   // forgetting a user keeps the rest current
  assert(store_erase_all() == 0 && !store_is_stamped(7));
}

static void test_compaction_keeps_the_stamp(void)
{
  store_erase_all();
  add(100, 3);
  assert(store_stamp(42) == 0);
  for (int i = 0; i < 3000; i++)  // compacts several times
    assert(add(i % 5, i) == 0);
  assert(store_is_stamped(42) && held(100) == 3);
}

static void test_a_stamp_cut_short_is_no_stamp(void)
{
  store_erase_all();
  add(1, 1);
  stamp()->model = 9;  // power lost after the model word, before the magic
  assert(!store_is_stamped(9));
}

static void test_a_record_from_before_the_stamp_is_no_stamp(void)
{
  // Firmware before the stamp kept its first record where the stamp now is
  store_erase_all();
  records[0] = (record_t){0xffffffffu, made_up(4, 1)};
  assert(!store_is_stamped(4) && !store_is_empty());
  assert(store_stamp(7) == -1);  // so a rebuild has to erase it first
}

int main(void)
{
  test_added_gestures_are_held();
  test_adding_a_held_slot_replaces_it();
  test_erasing_one_slot_leaves_the_others();
  test_erase_all_holds_nothing();
  test_no_more_than_the_maximum_are_held();
  test_a_negative_slot_is_refused();
  test_the_sector_filling_up_keeps_what_is_held();
  test_a_replace_cut_short_holds_the_slot_once();
  test_leftover_bytes_are_not_held();
  test_a_stamp_marks_the_model_until_an_erase();
  test_compaction_keeps_the_stamp();
  test_a_stamp_cut_short_is_no_stamp();
  test_a_record_from_before_the_stamp_is_no_stamp();
  puts("ok");
  return 0;
}
