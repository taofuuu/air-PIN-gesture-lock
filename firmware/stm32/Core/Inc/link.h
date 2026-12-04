/* STM32 <-> ESP32 UART link protocol (STRUCTURE.md interface 4, 115200 8N1).
 *
 * Line-oriented text messages (one line per message, '\n' terminated):
 *   STM32 -> ESP32:  MATCH <slot>    (plain int; the slot whose secret gesture opened, ADR 0008)
 *                    NO MATCH        (a failed attempt)
 *                    UNSURE          (junk, never a failed attempt)
 *                    UNLOCK OK
 *                    UNLOCK FAIL
 *   ESP32 -> STM32:  OPEN            (remote unlock command from the dashboard)
 *
 * Uses a dedicated UART (never USART2, which stays free for ST-LINK USB serial).
 * Core formatting and parsing are HAL-independent so link.c compiles and tests on a PC.
 */
#ifndef LINK_H
#define LINK_H

#include <stddef.h>
#include <stdint.h>

typedef enum {
  LINK_CMD_NONE = 0,
  LINK_CMD_OPEN
} link_cmd_t;

typedef void (*link_tx_fn)(const uint8_t *data, size_t len);

/* Initializes the link module with a byte-transmit callback and resets the RX line buffer. */
void link_init(link_tx_fn tx_fn);

/* Resets the incoming line parser buffer. */
void link_rx_reset(void);

/* Transmits one protocol line to the ESP32. */
void link_send_match(int32_t slot);
void link_send_no_match(void);
void link_send_unsure(void);
void link_send_unlock_ok(void);
void link_send_unlock_fail(void);

/* Feeds one received UART byte into the line parser. Returns LINK_CMD_OPEN when "OPEN\n" arrives. */
link_cmd_t link_feed_byte(uint8_t byte);

/* Convenience wrapper to feed a chunk of bytes; returns LINK_CMD_OPEN if seen in the chunk. */
link_cmd_t link_feed_bytes(const uint8_t *data, size_t len);

#ifdef USE_HAL_DRIVER
#include "stm32f4xx_hal.h"
/* Convenience initializer for STM32 HAL: binds transmission to a dedicated UART (e.g. &huart1). */
void link_init_uart(UART_HandleTypeDef *huart);
#endif

#endif /* LINK_H */
