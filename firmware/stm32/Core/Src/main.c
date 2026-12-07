/* USER CODE BEGIN Header */
/**
  ******************************************************************************
  * @file           : main.c
  * @brief          : Main program body
  ******************************************************************************
  * @attention
  *
  * Copyright (c) 2026 STMicroelectronics.
  * All rights reserved.
  *
  * This software is licensed under terms that can be found in the LICENSE file
  * in the root directory of this software component.
  * If no LICENSE file comes with this software, it is provided AS-IS.
  *
  ******************************************************************************
  */
/* USER CODE END Header */
/* Includes ------------------------------------------------------------------*/
#include "main.h"

/* Private includes ----------------------------------------------------------*/
/* USER CODE BEGIN Includes */
#include <stdio.h>
#include "button.h"
#include "enrol.h"
#include "imu.h"
#include "link.h"
#include "rebuild.h"
#include "relay.h"
#include "secret.h"
#include "store.h"
#include "tool.h"
/* USER CODE END Includes */

/* Private typedef -----------------------------------------------------------*/
/* USER CODE BEGIN PTD */
typedef enum
{
  LOCK_READY,         // the secret gestures in flash were described by this model
  LOCK_REBUILDING,    // asked the ESP32 for every enrolled user's takes (ADR 0005): opens for nobody
  LOCK_REBUILD_WAIT,  // the rebuild failed: ask again later, still opening for nobody
} lock_state_t;
/* USER CODE END PTD */

/* Private define ------------------------------------------------------------*/
/* USER CODE BEGIN PD */
#define SAMPLE_PERIOD_MS 10
#define MAX_READ_FAILS   10  // consecutive failed reads before re-running imu_init()
#define LINK_RX_SIZE     1024u    // what the ESP32 may send while the loop is busy: ~90 ms at 115200 baud
#define REBUILD_SILENCE_MS 30000u // no take for this long after REBUILD: ask again (the ESP32 may have been off)
#define REBUILD_RETRY_MS   60000u // after REBUILD FAIL or a flash failure
/* USER CODE END PD */

/* Private macro -------------------------------------------------------------*/
/* USER CODE BEGIN PM */

/* USER CODE END PM */

/* Private variables ---------------------------------------------------------*/
I2C_HandleTypeDef hi2c1;

UART_HandleTypeDef huart1;
UART_HandleTypeDef huart2;

/* USER CODE BEGIN PV */
static imu_sample_t recording[SECRET_MAX_SAMPLES];  // one button hold, or while rebuilding one received take
static size_t recorded;
static secret_gesture_t stored[STORE_MAX_SLOTS];  // read back from flash for each gesture
static uint8_t link_rx_byte;
// Bytes from the ESP32: the UART interrupt adds them, the loop feeds them to link.c (no parsing in the interrupt)
static volatile uint8_t link_rx[LINK_RX_SIZE];
static volatile uint16_t link_rx_head, link_rx_tail;
static volatile uint8_t link_rx_lost;  // a byte was lost: LINK_LOST_BYTE goes in before the next one
static uint32_t model;                 // secret_model(), worked out once at boot
static lock_state_t lock_state;
static uint32_t lock_state_ms;         // when REBUILD was sent, a take last came, or the rebuild failed
static rebuild_t rebuild;
static enrol_t enrol;                  // ~37 KB: five whole tries are kept until they agree and are sent
static uint32_t next_sample;
/* USER CODE END PV */

/* Private function prototypes -----------------------------------------------*/
void SystemClock_Config(void);
static void MX_GPIO_Init(void);
static void MX_USART2_UART_Init(void);
static void MX_I2C1_Init(void);
static void MX_USART1_UART_Init(void);
/* USER CODE BEGIN PFP */

/* USER CODE END PFP */

/* Private user code ---------------------------------------------------------*/
/* USER CODE BEGIN 0 */
int __io_putchar(int ch)
{
  HAL_UART_Transmit(&huart2, (uint8_t *)&ch, 1, HAL_MAX_DELAY);
  return ch;
}

/* Reads the recording just finished against the secret gestures in flash and reports it
 * (ADR 0008). Only a match opens; with nothing stored, nothing does. */
static void finish_gesture(void)
{
  uint32_t start = HAL_GetTick();
  int slot = secret_read(recording, recorded, stored, store_load(stored));
  unsigned long ms = HAL_GetTick() - start;
  if (slot == SECRET_UNSURE)
  {
    printf("UNSURE, %lu ms\r\n", ms);
    link_send_unsure();  // never a failed attempt (ADR 0002)
    return;
  }
  if (slot == SECRET_NO_MATCH)
  {
    printf("NO MATCH, %lu ms\r\n", ms);
    link_send_no_match();
    return;
  }
  printf("MATCH %ld, %lu ms\r\n", (long)slot, ms);
  link_send_match(slot);
  if (relay_open(HAL_GetTick()))
  {
    printf("UNLOCK\r\n");
    link_send_unlock_ok();
  }
  else
    link_send_unlock_fail();
}

/* One hold while enrolling (enrol.h): said on the debug serial and told to the dashboard (link.h). The line
 * goes out before enrol_poll() starts on the takes, so it never lands inside one. */
static void finish_try(void)
{
  static const char *const said[] = {
      [ENROL_TAKEN] = "taken",
      [ENROL_AGAIN] = "junk, too short or too long: do it again",
      [ENROL_MISMATCHED] = "unlike the others: do it again",
      [ENROL_COMMON_SHAPE] = "too close to a common shape: start again with another gesture",
  };
  static const link_try_t told[] = {
      [ENROL_TAKEN] = LINK_TRY_TAKEN,
      [ENROL_AGAIN] = LINK_TRY_AGAIN,
      [ENROL_MISMATCHED] = LINK_TRY_REDO,
      [ENROL_COMMON_SHAPE] = LINK_TRY_COMMON,
      [ENROL_AGREED] = LINK_TRY_AGREED,
  };
  enrol_hold_t result = enrol_hold(&enrol, recording, recorded);
  // n is the try just kept, the last of the five, or the one the next hold fills
  int n = result == ENROL_TAKEN ? enrol.next : result == ENROL_AGREED ? SECRET_TRIES : enrol.next + 1;
  link_send_try(enrol.slot, told[result], n);
  if (result == ENROL_AGREED)
    printf("ENROL all %d agree, sending them\r\n", SECRET_TRIES);
  else
    printf("ENROL %s, next try %d\r\n", said[result], enrol.next + 1);
}

static void remote_open(void)
{
  printf("REMOTE OPEN\r\n");
  if (relay_open(HAL_GetTick()))
  {
    printf("UNLOCK\r\n");
    link_send_unlock_ok();
  }
  else
    link_send_unlock_fail();
}

/* ADR 0005: the secret gestures in flash weren't described by this model, or a rebuild never finished.
 * Erase them and ask the ESP32 for every enrolled user's takes. The erase comes first: it stalls the CPU
 * for 1-2 s, when the ESP32 has no reason to be sending. */
static void start_rebuild(void)
{
  printf("REBUILD, model %08lx\r\n", (unsigned long)model);
  if (!store_is_empty() && store_erase_all() != 0)
    printf("flash failed\r\n");  // storing will fail too, and the rebuild be tried again
  rebuild_start(&rebuild);
  link_accept_takes(recording, SECRET_MAX_SAMPLES);
  link_send_rebuild();
  lock_state = LOCK_REBUILDING;
  lock_state_ms = HAL_GetTick();
}

static void rebuild_later(const char *why)
{
  printf("REBUILD FAILED, %s: again in %lu s\r\n", why, (unsigned long)(REBUILD_RETRY_MS / 1000));
  link_accept_takes(NULL, 0);
  lock_state = LOCK_REBUILD_WAIT;
  lock_state_ms = HAL_GetTick();
}

static void finish_rebuild(void)
{
  if (rebuild_finish(&rebuild) != 0 || store_stamp(model) != 0)
  {
    rebuild_later("flash failed");
    return;
  }
  link_accept_takes(NULL, 0);
  lock_state = LOCK_READY;
  printf("READY, %u secret gestures, %u users must enrol again\r\n", (unsigned)rebuild.stored,
         (unsigned)rebuild.lost);
}

static void handle_link(link_event_t ev)
{
  switch (ev.cmd)
  {
  case LINK_CMD_OPEN:
    remote_open();  // still works while rebuilding: the dashboard's user is not opening by gesture
    break;
  case LINK_CMD_FORGET:
    printf("FORGET %ld\r\n", (long)ev.slot);
    if (store_erase(ev.slot) != 0)
      printf("flash failed\r\n");
    break;
  case LINK_CMD_TAKE_RECEIVED:
    // Described (and maybe stored) before the answer, so the next take can't arrive during a flash write
    if (lock_state == LOCK_REBUILDING)
    {
      rebuild_take(&rebuild, ev.slot, ev.take, recording, ev.samples);
      lock_state_ms = HAL_GetTick();
    }
    link_take_used();
    link_send_rec_answer(ev.slot, ev.take, lock_state == LOCK_REBUILDING);
    break;
  case LINK_CMD_TAKE_REFUSED:
    if (lock_state == LOCK_REBUILDING)
      lock_state_ms = HAL_GetTick();  // the ESP32 is sending: it will send that take again
    link_send_rec_answer(ev.slot, ev.take, 0);
    break;
  case LINK_CMD_REBUILD_DONE:
    if (lock_state == LOCK_REBUILDING)
      finish_rebuild();
    break;
  case LINK_CMD_REBUILD_FAIL:
    if (lock_state == LOCK_REBUILDING)
      rebuild_later("the ESP32 could not send the takes");
    break;
  case LINK_CMD_ENROL:
    // Either way the dashboard's reservation just runs out
    if (lock_state != LOCK_READY)
    {
      printf("ENROL %ld not started: rebuilding\r\n", (long)ev.slot);
      break;
    }
    // Refused before any take is sent: once the fifth is stored, the user's old slot is retired
    if (store_load(stored) >= STORE_MAX_SLOTS)
    {
      printf("ENROL %ld not started: %d slots already held\r\n", (long)ev.slot, STORE_MAX_SLOTS);
      break;
    }
    printf("ENROL %ld: make your secret gesture %d times\r\n", (long)ev.slot, SECRET_TRIES);
    enrol_start(&enrol, ev.slot, HAL_GetTick());
    next_sample = HAL_GetTick();  // sampling starts now for the lead-in, not at an old schedule
    break;
  case LINK_CMD_ENROL_STOP:
    printf("ENROL STOP\r\n");
    enrol_stop(&enrol);
    break;
  case LINK_CMD_TAKE_ANSWER:
    enrol_answer(&enrol, ev.slot, ev.take, ev.ok);
    break;
  case LINK_CMD_NONE:
    break;
  }
}

/* Feeds link.c what the UART interrupt has kept, and asks again for a rebuild that has gone quiet. */
static void service_link(void)
{
  while (link_rx_tail != link_rx_head)
  {
    uint8_t byte = link_rx[link_rx_tail];
    link_rx_tail = (uint16_t)((link_rx_tail + 1u) % LINK_RX_SIZE);
    handle_link(link_feed_byte(byte, HAL_GetTick()));
  }
  handle_link(link_poll(HAL_GetTick()));

  int enrolled = enrol_poll(&enrol, HAL_GetTick);
  if (enrolled != 0)
    printf(enrolled > 0 ? "ENROLLED slot %ld\r\n" : "ENROL FAILED, slot %ld\r\n", (long)enrol.slot);
  if (enrolled < 0)  // else the dashboard waits for takes that will not come
    link_send_try(enrol.slot, LINK_TRY_FAILED, SECRET_TRIES);

  uint32_t quiet = HAL_GetTick() - lock_state_ms;
  if ((lock_state == LOCK_REBUILDING && quiet > REBUILD_SILENCE_MS) ||
      (lock_state == LOCK_REBUILD_WAIT && quiet > REBUILD_RETRY_MS))
    start_rebuild();
}

/* Called only from the UART interrupt. A byte with no room is lost, and LINK_LOST_BYTE takes its place
 * once there is room, so the line it was in reads as junk. */
static void link_rx_put(uint8_t byte)
{
  unsigned room = (LINK_RX_SIZE + link_rx_tail - link_rx_head - 1u) % LINK_RX_SIZE;
  if (room < (link_rx_lost ? 2u : 1u))
  {
    link_rx_lost = 1;
    return;
  }
  if (link_rx_lost)
  {
    link_rx[link_rx_head] = LINK_LOST_BYTE;
    link_rx_head = (uint16_t)((link_rx_head + 1u) % LINK_RX_SIZE);
    link_rx_lost = 0;
  }
  link_rx[link_rx_head] = byte;
  link_rx_head = (uint16_t)((link_rx_head + 1u) % LINK_RX_SIZE);
}
/* USER CODE END 0 */

/**
  * @brief  The application entry point.
  * @retval int
  */
int main(void)
{

  /* USER CODE BEGIN 1 */
  imu_sample_t s;
  int read_fails = 0;
  /* USER CODE END 1 */

  /* MCU Configuration--------------------------------------------------------*/

  /* Reset of all peripherals, Initializes the Flash interface and the Systick. */
  HAL_Init();

  /* USER CODE BEGIN Init */

  /* USER CODE END Init */

  /* Configure the system clock */
  SystemClock_Config();

  /* USER CODE BEGIN SysInit */

  /* USER CODE END SysInit */

  /* Initialize all configured peripherals */
  MX_GPIO_Init();
  MX_USART2_UART_Init();
  MX_I2C1_Init();
  MX_USART1_UART_Init();
  /* USER CODE BEGIN 2 */
  printf("WHO_AM_I = 0x%02X\r\n", imu_init());
#ifdef TOOL
  tool_run();  // a bench firmware replaces the lock's loop, see tool.h; never returns
#endif
  link_init_uart(&huart1);
  HAL_UART_Receive_IT(&huart1, &link_rx_byte, 1);
  next_sample = HAL_GetTick();
  model = secret_model();
  if (store_is_stamped(model))
    printf("READY, %u secret gestures\r\n", (unsigned)store_load(stored));
  else
    start_rebuild();  // a new model, a store from before stamps, or a rebuild cut short
  /* USER CODE END 2 */

  /* Infinite loop */
  /* USER CODE BEGIN WHILE */
  while (1)
  {
    /* USER CODE END WHILE */

    /* USER CODE BEGIN 3 */
    // KY-004 S is pulled up and reads low while pressed
    int pressed = HAL_GPIO_ReadPin(BUTTON_GPIO_Port, BUTTON_Pin) == GPIO_PIN_RESET;
    switch (button_update(pressed, HAL_GetTick()))
    {
    case BUTTON_PRESSED:
      recorded = 0;
      next_sample = HAL_GetTick();  // first sample now, not at the old schedule
      break;
    case BUTTON_GESTURE:
      if (enrol.state == ENROL_RECORDING)
        finish_try();
      else if (enrol.state == ENROL_SENDING)
        printf("SENDING TAKES, not read\r\n");  // the wand is reserved while someone enrols
      else if (lock_state == LOCK_READY)
        finish_gesture();
      else
        printf("REBUILDING, not read\r\n");  // neither a match nor a failed attempt
      break;
    case BUTTON_DOUBLE_TAP:  // nothing to reset: one hold is one whole attempt
    case BUTTON_NONE:
      break;
    }

    service_link();

    int unlocked = relay_update(HAL_GetTick());
    HAL_GPIO_WritePin(RELAY_GPIO_Port, RELAY_Pin, unlocked ? RELAY_ON : RELAY_OFF);
    HAL_GPIO_WritePin(LD2_GPIO_Port, LD2_Pin, unlocked ? GPIO_PIN_SET : GPIO_PIN_RESET);  // shows it without the relay

    // Signed difference keeps working when the tick counter wraps around
    // While rebuilding, recording holds the take crossing the link: a hold isn't recorded.
    // While enrolling, the samples between holds are kept too, for each take's lead-in.
    if (lock_state == LOCK_READY && (button_held() || enrol.state == ENROL_RECORDING) &&
        (int32_t)(HAL_GetTick() - next_sample) >= 0)
    {
      next_sample += SAMPLE_PERIOD_MS;
      if (imu_read(&s) == 0)
      {
        // A hold past 6 s keeps only its start but counts on, so enrolment can refuse it as ml/collect.py does
        if (!button_held())
          enrol_idle_sample(&enrol, &s);
        else if (recorded++ < SECRET_MAX_SAMPLES)
          recording[recorded - 1] = s;
        read_fails = 0;
      }
      else if (++read_fails >= MAX_READ_FAILS)
      {
        // The bus can stick at runtime too (a jumper pops out and back). imu_init() frees it
        // and reapplies the settings.
        read_fails = 0;
        printf("imu reset, WHO_AM_I = 0x%02X\r\n", imu_init());
        next_sample = HAL_GetTick();  // recovery takes ~50-90 ms; don't burst to catch up
      }
    }
  }
  /* USER CODE END 3 */
}

/**
  * @brief System Clock Configuration
  * @retval None
  */
void SystemClock_Config(void)
{
  RCC_OscInitTypeDef RCC_OscInitStruct = {0};
  RCC_ClkInitTypeDef RCC_ClkInitStruct = {0};

  /** Configure the main internal regulator output voltage
  */
  __HAL_RCC_PWR_CLK_ENABLE();
  __HAL_PWR_VOLTAGESCALING_CONFIG(PWR_REGULATOR_VOLTAGE_SCALE1);

  /** Initializes the RCC Oscillators according to the specified parameters
  * in the RCC_OscInitTypeDef structure.
  */
  RCC_OscInitStruct.OscillatorType = RCC_OSCILLATORTYPE_HSI;
  RCC_OscInitStruct.HSIState = RCC_HSI_ON;
  RCC_OscInitStruct.HSICalibrationValue = RCC_HSICALIBRATION_DEFAULT;
  RCC_OscInitStruct.PLL.PLLState = RCC_PLL_ON;
  RCC_OscInitStruct.PLL.PLLSource = RCC_PLLSOURCE_HSI;
  RCC_OscInitStruct.PLL.PLLM = 16;
  RCC_OscInitStruct.PLL.PLLN = 336;
  RCC_OscInitStruct.PLL.PLLP = RCC_PLLP_DIV4;
  RCC_OscInitStruct.PLL.PLLQ = 4;
  if (HAL_RCC_OscConfig(&RCC_OscInitStruct) != HAL_OK)
  {
    Error_Handler();
  }

  /** Initializes the CPU, AHB and APB buses clocks
  */
  RCC_ClkInitStruct.ClockType = RCC_CLOCKTYPE_HCLK|RCC_CLOCKTYPE_SYSCLK
                              |RCC_CLOCKTYPE_PCLK1|RCC_CLOCKTYPE_PCLK2;
  RCC_ClkInitStruct.SYSCLKSource = RCC_SYSCLKSOURCE_PLLCLK;
  RCC_ClkInitStruct.AHBCLKDivider = RCC_SYSCLK_DIV1;
  RCC_ClkInitStruct.APB1CLKDivider = RCC_HCLK_DIV2;
  RCC_ClkInitStruct.APB2CLKDivider = RCC_HCLK_DIV1;

  if (HAL_RCC_ClockConfig(&RCC_ClkInitStruct, FLASH_LATENCY_2) != HAL_OK)
  {
    Error_Handler();
  }
}

/**
  * @brief I2C1 Initialization Function
  * @param None
  * @retval None
  */
static void MX_I2C1_Init(void)
{

  /* USER CODE BEGIN I2C1_Init 0 */

  /* USER CODE END I2C1_Init 0 */

  /* USER CODE BEGIN I2C1_Init 1 */

  /* USER CODE END I2C1_Init 1 */
  hi2c1.Instance = I2C1;
  hi2c1.Init.ClockSpeed = 100000;
  hi2c1.Init.DutyCycle = I2C_DUTYCYCLE_2;
  hi2c1.Init.OwnAddress1 = 0;
  hi2c1.Init.AddressingMode = I2C_ADDRESSINGMODE_7BIT;
  hi2c1.Init.DualAddressMode = I2C_DUALADDRESS_DISABLE;
  hi2c1.Init.OwnAddress2 = 0;
  hi2c1.Init.GeneralCallMode = I2C_GENERALCALL_DISABLE;
  hi2c1.Init.NoStretchMode = I2C_NOSTRETCH_DISABLE;
  if (HAL_I2C_Init(&hi2c1) != HAL_OK)
  {
    Error_Handler();
  }
  /* USER CODE BEGIN I2C1_Init 2 */

  /* USER CODE END I2C1_Init 2 */

}

/**
  * @brief USART1 Initialization Function
  * @param None
  * @retval None
  */
static void MX_USART1_UART_Init(void)
{
  /* USER CODE BEGIN USART1_Init 0 */

  /* USER CODE END USART1_Init 0 */

  /* USER CODE BEGIN USART1_Init 1 */

  /* USER CODE END USART1_Init 1 */
  huart1.Instance = USART1;
  huart1.Init.BaudRate = 115200;
  huart1.Init.WordLength = UART_WORDLENGTH_8B;
  huart1.Init.StopBits = UART_STOPBITS_1;
  huart1.Init.Parity = UART_PARITY_NONE;
  huart1.Init.Mode = UART_MODE_TX_RX;
  huart1.Init.HwFlowCtl = UART_HWCONTROL_NONE;
  huart1.Init.OverSampling = UART_OVERSAMPLING_16;
  if (HAL_UART_Init(&huart1) != HAL_OK)
  {
    Error_Handler();
  }
  /* USER CODE BEGIN USART1_Init 2 */

  /* USER CODE END USART1_Init 2 */
}

/**
  * @brief USART2 Initialization Function
  * @param None
  * @retval None
  */
static void MX_USART2_UART_Init(void)
{

  /* USER CODE BEGIN USART2_Init 0 */

  /* USER CODE END USART2_Init 0 */

  /* USER CODE BEGIN USART2_Init 1 */

  /* USER CODE END USART2_Init 1 */
  huart2.Instance = USART2;
  huart2.Init.BaudRate = 115200;
  huart2.Init.WordLength = UART_WORDLENGTH_8B;
  huart2.Init.StopBits = UART_STOPBITS_1;
  huart2.Init.Parity = UART_PARITY_NONE;
  huart2.Init.Mode = UART_MODE_TX_RX;
  huart2.Init.HwFlowCtl = UART_HWCONTROL_NONE;
  huart2.Init.OverSampling = UART_OVERSAMPLING_16;
  if (HAL_UART_Init(&huart2) != HAL_OK)
  {
    Error_Handler();
  }
  /* USER CODE BEGIN USART2_Init 2 */

  /* USER CODE END USART2_Init 2 */

}

/**
  * @brief GPIO Initialization Function
  * @param None
  * @retval None
  */
static void MX_GPIO_Init(void)
{
  GPIO_InitTypeDef GPIO_InitStruct = {0};
  /* USER CODE BEGIN MX_GPIO_Init_1 */

  /* USER CODE END MX_GPIO_Init_1 */

  /* GPIO Ports Clock Enable */
  __HAL_RCC_GPIOC_CLK_ENABLE();
  __HAL_RCC_GPIOH_CLK_ENABLE();
  __HAL_RCC_GPIOA_CLK_ENABLE();
  __HAL_RCC_GPIOB_CLK_ENABLE();

  /*Configure GPIO pin Output Level */
  HAL_GPIO_WritePin(GPIOA, LD2_Pin|RELAY_Pin, GPIO_PIN_RESET);

  /*Configure GPIO pin : B1_Pin */
  GPIO_InitStruct.Pin = B1_Pin;
  GPIO_InitStruct.Mode = GPIO_MODE_IT_FALLING;
  GPIO_InitStruct.Pull = GPIO_NOPULL;
  HAL_GPIO_Init(B1_GPIO_Port, &GPIO_InitStruct);

  /*Configure GPIO pins : LD2_Pin RELAY_Pin */
  GPIO_InitStruct.Pin = LD2_Pin|RELAY_Pin;
  GPIO_InitStruct.Mode = GPIO_MODE_OUTPUT_PP;
  GPIO_InitStruct.Pull = GPIO_NOPULL;
  GPIO_InitStruct.Speed = GPIO_SPEED_FREQ_LOW;
  HAL_GPIO_Init(GPIOA, &GPIO_InitStruct);

  /*Configure GPIO pin : BUTTON_Pin */
  GPIO_InitStruct.Pin = BUTTON_Pin;
  GPIO_InitStruct.Mode = GPIO_MODE_INPUT;
  GPIO_InitStruct.Pull = GPIO_PULLUP;
  HAL_GPIO_Init(BUTTON_GPIO_Port, &GPIO_InitStruct);

  /* USER CODE BEGIN MX_GPIO_Init_2 */

  /* USER CODE END MX_GPIO_Init_2 */
}

/* USER CODE BEGIN 4 */
void HAL_UART_RxCpltCallback(UART_HandleTypeDef *huart)
{
  if (huart->Instance == USART1)
  {
    link_rx_put(link_rx_byte);
    HAL_UART_Receive_IT(&huart1, &link_rx_byte, 1);
  }
}

void HAL_UART_ErrorCallback(UART_HandleTypeDef *huart)
{
  if (huart->Instance == USART1)
  {
    link_rx_lost = 1;  // an overrun or a garbled byte: the line it was in must not be read
    HAL_UART_Receive_IT(&huart1, &link_rx_byte, 1);
  }
}
/* USER CODE END 4 */

/**
  * @brief  This function is executed in case of error occurrence.
  * @retval None
  */
void Error_Handler(void)
{
  /* USER CODE BEGIN Error_Handler_Debug */
  /* User can add his own implementation to report the HAL error return state */
  __disable_irq();
  while (1)
  {
  }
  /* USER CODE END Error_Handler_Debug */
}
#ifdef USE_FULL_ASSERT
/**
  * @brief  Reports the name of the source file and the source line number
  *         where the assert_param error has occurred.
  * @param  file: pointer to the source file name
  * @param  line: assert_param error line source number
  * @retval None
  */
void assert_failed(uint8_t *file, uint32_t line)
{
  /* USER CODE BEGIN 6 */
  /* User can add his own implementation to report the file name and line number,
     ex: printf("Wrong parameters value: file %s on line %d\r\n", file, line) */
  /* USER CODE END 6 */
}
#endif /* USE_FULL_ASSERT */
