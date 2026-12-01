/* HwTest build configuration: the lock without the model. One button click opens the relay for
 * RELAY_OPEN_MS where the lock would classify gestures and check the PIN. Prints the gyro, the
 * button and the lock state 10 times a second. The RELAY pin is set up in the .ioc and the pulse
 * timed by relay.c, the same as in the lock. */
#include "tool.h"

#ifdef TOOL_HW_TEST
#include <stdio.h>
#include "imu.h"
#include "main.h"
#include "relay.h"

#define PRINT_PERIOD_MS 100   // 10 lines a second, slow enough to read in a terminal
#define DEBOUNCE_MS     20    // the button must hold steady this long to count

static int btn_down(void)
{
  // KY-004 S is pulled up and reads low while pressed, as in the lock
  return HAL_GPIO_ReadPin(BUTTON_GPIO_Port, BUTTON_Pin) == GPIO_PIN_RESET;
}

void tool_run(void)
{
  uint32_t next_print, now, btn_changed = 0;
  imu_sample_t s;
  int raw, last_raw, pressed, unlocked;

  next_print = HAL_GetTick();
  pressed = last_raw = btn_down();  // so a button reading pressed at reset can't open the lock

  while (1)
  {
    now = HAL_GetTick();

    raw = btn_down();
    if (raw != last_raw)
    {
      last_raw = raw;
      btn_changed = now;
    }
    if (raw != pressed && now - btn_changed >= DEBOUNCE_MS)
    {
      pressed = raw;
      // The lock decides here: gesture_classify(), then pin_add() == PIN_OK.
      // relay_open() ignores clicks while open or cooling down, so the solenoid gets one pulse.
      if (pressed)
        relay_open(now);
    }

    unlocked = relay_update(now);
    HAL_GPIO_WritePin(RELAY_GPIO_Port, RELAY_Pin, unlocked ? RELAY_ON : RELAY_OFF);

    // Signed difference keeps working when the tick counter wraps around
    if ((int32_t)(now - next_print) >= 0)
    {
      next_print += PRINT_PERIOD_MS;
      if (imu_read(&s) == 0)
        printf("gx=%6d gy=%6d gz=%6d  ", s.gx, s.gy, s.gz);  // raw counts, 65.5 = 1 deg/s
      else
        printf("IMU READ FAILED  ");
      printf("btn=%d lock=%s\r\n", pressed, unlocked ? "OPEN" : "LOCKED");
    }
  }
}
#endif /* TOOL_HW_TEST */
