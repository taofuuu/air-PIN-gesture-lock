/* GestureTest build configuration: the secret-gesture lock on the bench, before the dashboard can enrol
 * anyone (#60, #62-#64). Hold the KY-004, make a gesture and release. Each hold is read against the
 * secret gestures in flash, the answer and how long secret_read() took are printed, and a match opens
 * the relay as in the lock. Type into the ST-LINK serial port, one command per line:
 *   e        enrol a new slot from the next five holds
 *   f <n>    forget slot n
 *   x        forget every slot
 * Enrolling stamps the store with the model (store.h), so the lock build keeps what was enrolled here.
 *   l        list the slots held
 *   p        also print each hold's samples and description, to check the board against the PC: save
 *            the samples as a .csv in a folder of its own and run, from the repo root,
 *              python firmware/stm32/test/make_secret_fixture.py --describe <that .csv> */
#include "tool.h"

#ifdef TOOL_GESTURE_TEST
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include "imu.h"
#include "main.h"
#include "relay.h"
#include "secret.h"
#include "store.h"

#define SAMPLE_PERIOD_MS 10  // 100 Hz, matches the MPU-6050 sample rate set in imu.c
#define LENGTH SECRET_GESTURE_MODEL_DESCRIPTION_LENGTH

extern UART_HandleTypeDef huart2;

static imu_sample_t recording[SECRET_MAX_SAMPLES];
static secret_gesture_t stored[STORE_MAX_SLOTS];
static float tries[SECRET_TRIES][LENGTH];
static int next_try = -1;  // while enrolling, the try the next hold fills, 0-4
static int redo;           // the next hold redoes one try, so enrol right after
static int print_recordings;

static void list(void)
{
  size_t n = store_load(stored);
  printf("%u slots held:", (unsigned)n);
  for (size_t i = 0; i < n; i++)
    printf(" %ld", (long)stored[i].slot);
  printf("\r\n");
}

/* To 6 decimals, as make_secret_fixture.py --describe prints it. newlib-nano's printf has no %f. */
static void print_description(const float *description)
{
  for (int i = 0; i < LENGTH; i++)
  {
    long millionths = lroundf(fabsf(description[i]) * 1e6f);
    printf("%s%ld.%06ld%s", description[i] < 0 ? "-" : "", millionths / 1000000, millionths % 1000000,
           i == LENGTH - 1 ? "\r\n" : " ");
  }
}

/* One past the highest slot held. Only the bench picks slots: in the lock the dashboard does (ADR 0008). */
static int32_t new_slot(void)
{
  int32_t slot = 0;
  size_t n = store_load(stored);
  for (size_t i = 0; i < n; i++)
    if (stored[i].slot >= slot)
      slot = stored[i].slot + 1;
  return slot;
}

static void enrol_try(size_t n)
{
  if (secret_describe(recording, n, tries[next_try]) != 0)
  {
    printf("try %d is junk, do it again\r\n", next_try + 1);
    return;
  }
  if (print_recordings)
    print_description(tries[next_try]);
  printf("try %d of %d taken\r\n", next_try + 1, SECRET_TRIES);
  if (!redo && ++next_try < SECRET_TRIES)
    return;

  secret_gesture_t gesture = {new_slot(), {0}};
  int try_number;
  redo = 0;
  switch (secret_enrol(tries, gesture.description, &try_number))
  {
  case SECRET_ENROLLED:
    if (store_add(&gesture) == 0)
    {
      printf("enrolled slot %ld\r\n", (long)gesture.slot);
      // Described by this model, so the lock build keeps it rather than rebuilding (ADR 0005)
      if (store_stamp(secret_model()) != 0)
        printf("not stamped, so the lock will rebuild over it: x, then enrol again, to keep it\r\n");
    }
    else
      printf("not stored: %d slots already held, or flash failed\r\n", STORE_MAX_SLOTS);
    break;
  case SECRET_MISMATCHED_TRY:
    printf("try %d is unlike the others, do it again\r\n", try_number);
    next_try = try_number - 1;
    redo = 1;
    return;
  case SECRET_COMMON_SHAPE:
    printf("too close to a common shape, enrol another gesture\r\n");
    break;
  }
  next_try = -1;
}

static void finish_hold(size_t n)
{
  if (print_recordings)
  {
    printf("ax,ay,az,gx,gy,gz,btn\r\n");
    for (size_t t = 0; t < n; t++)
      printf("%d,%d,%d,%d,%d,%d,1\r\n", recording[t].ax, recording[t].ay, recording[t].az, recording[t].gx,
             recording[t].gy, recording[t].gz);
  }
  if (next_try >= 0)
  {
    enrol_try(n);
    return;
  }

  uint32_t start = HAL_GetTick();
  int slot = secret_read(recording, n, stored, store_load(stored));
  unsigned long ms = HAL_GetTick() - start;
  if (slot >= 0)
    printf("MATCH %ld", (long)slot);
  else
    printf(slot == SECRET_UNSURE ? "UNSURE" : "NO MATCH");
  printf(", %u samples, %lu ms\r\n", (unsigned)n, ms);
  float description[LENGTH];
  if (print_recordings && secret_describe(recording, n, description) == 0)
    print_description(description);
  if (slot >= 0 && relay_open(HAL_GetTick()))
    printf("UNLOCK\r\n");
}

static void command(const char *line)
{
  switch (line[0])
  {
  case 'e':
    next_try = 0;
    redo = 0;
    printf("enrolling: make your secret gesture %d times\r\n", SECRET_TRIES);
    break;
  case 'f':
  {
    char *end;
    long slot = strtol(line + 1, &end, 10);
    if (end == line + 1)  // no number: atol's 0 would forget slot 0
    {
      printf("f <slot>: which slot to forget\r\n");
      break;
    }
    printf(store_erase(slot) == 0 ? "forgotten\r\n" : "flash failed\r\n");
    list();
    break;
  }
  case 'x':
    printf(store_erase_all() == 0 ? "all forgotten\r\n" : "flash failed\r\n");
    break;
  case 'l':
    list();
    break;
  case 'p':
    print_recordings = !print_recordings;
    printf("printing samples and descriptions %s\r\n", print_recordings ? "on" : "off");
    break;
  }
}

void tool_run(void)
{
  uint32_t next_sample = HAL_GetTick();
  size_t recorded = 0;
  imu_sample_t s;
  char line[16];
  size_t line_length = 0;

  list();
  while (1)
  {
    if (__HAL_UART_GET_FLAG(&huart2, UART_FLAG_RXNE))
    {
      char c = (char)huart2.Instance->DR;
      if (c == '\r' || c == '\n')
      {
        line[line_length] = '\0';
        if (line_length > 0)
          command(line);
        line_length = 0;
      }
      else if (line_length < sizeof line - 1)
        line[line_length++] = c;
    }

    int unlocked = relay_update(HAL_GetTick());
    HAL_GPIO_WritePin(RELAY_GPIO_Port, RELAY_Pin, unlocked ? RELAY_ON : RELAY_OFF);
    HAL_GPIO_WritePin(LD2_GPIO_Port, LD2_Pin, unlocked ? GPIO_PIN_SET : GPIO_PIN_RESET);

    // Signed difference keeps working when the tick counter wraps around
    if ((int32_t)(HAL_GetTick() - next_sample) >= 0)
    {
      next_sample += SAMPLE_PERIOD_MS;
      // KY-004 S is pulled up and reads low while pressed, as in the lock
      int held = HAL_GPIO_ReadPin(BUTTON_GPIO_Port, BUTTON_Pin) == GPIO_PIN_RESET;
      if (imu_read(&s) == 0 && held && recorded < SECRET_MAX_SAMPLES)
        recording[recorded++] = s;
      if (!held && recorded > 0)
      {
        finish_hold(recorded);
        recorded = 0;
        next_sample = HAL_GetTick();  // don't rush to catch up on samples missed while reading
      }
    }
  }
}
#endif /* TOOL_GESTURE_TEST */
