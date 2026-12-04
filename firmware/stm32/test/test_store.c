/* store.c on a PC, over a RAM stand-in for its flash sector that, like flash, only ever clears bits
 * until the sector is erased. From firmware/stm32:
 *
 *   gcc -Wall -Itest/stub -ICore/Inc -ICore/AI Core/Src/store.c test/test_store.c -o test_store.exe
 *   ./test_store.exe
 */
#include <assert.h>
#include <stdio.h>

#include "store.h"

/* Stores a made-up secret gesture whose description starts first, 0.5. */
static int add(int32_t slot, float first)
{
  secret_gesture_t g = {slot, {first, 0.5f}};
  return store_add(&g);
}

/* The description held for slot, or -99 if none. */
static float held(int32_t slot)
{
  secret_gesture_t all[STORE_MAX_SLOTS];
  size_t n = store_load(all);
  float found = -99;
  for (size_t i = 0; i < n; i++)
    if (all[i].slot == slot)
    {
      assert(found == -99);  // never two for one slot
      assert(all[i].description[1] == 0.5f);
      found = all[i].description[0];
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

int main(void)
{
  test_added_gestures_are_held();
  test_adding_a_held_slot_replaces_it();
  test_erasing_one_slot_leaves_the_others();
  test_erase_all_holds_nothing();
  test_no_more_than_the_maximum_are_held();
  test_a_negative_slot_is_refused();
  test_the_sector_filling_up_keeps_what_is_held();
  puts("ok");
  return 0;
}
