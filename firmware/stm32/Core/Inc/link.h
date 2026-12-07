/* STM32 <-> ESP32 UART link protocol (STRUCTURE.md interface 4, 115200 8N1).
 *
 * Line-oriented text messages (one line per message, '\n' terminated):
 *   STM32 -> ESP32:  MATCH <slot>    (plain int; the slot whose secret gesture opened, ADR 0008)
 *                    NO MATCH        (a failed attempt)
 *                    UNSURE          (junk, never a failed attempt)
 *                    UNLOCK OK
 *                    UNLOCK FAIL
 *                    REBUILD         (send me every enrolled user's takes, ADR 0005)
 *                    TRY <slot> <TAKEN|AGAIN|REDO|COMMON|AGREED|FAILED> <1-5>   (how an enrolment went, enrol.h)
 *   ESP32 -> STM32:  OPEN           (remote unlock command from the dashboard)
 *                    FORGET <slot>   (that slot's user was deleted, ADR 0012)
 *                    REBUILD DONE    (every take has been sent and answered REC OK)
 *                    REBUILD FAIL    (the download or a take failed; nothing more is coming)
 *                    ENROL <slot>    (record a new secret gesture for that slot and send its five takes)
 *                    ENROL STOP      (the dashboard cancelled the enrolment)
 *   Either way:      REC <slot> <take> <rows>, the rows, END <crc32>, answered REC OK / REC FAIL
 *                    <slot> <take> (one enrolment take, take.h)
 *
 * Uses a dedicated UART (never USART2, which stays free for ST-LINK USB serial).
 * Core formatting and parsing are HAL-independent so link.c compiles and tests on a PC.
 */
#ifndef LINK_H
#define LINK_H

#include <stddef.h>
#include <stdint.h>

#include "imu.h"

typedef enum {
  LINK_CMD_NONE = 0,
  LINK_CMD_OPEN,
  LINK_CMD_FORGET,         // erase .slot
  LINK_CMD_TAKE_RECEIVED,  // a checked take, .samples gesture rows, is in the buffer link_accept_takes() gave:
                           // answer it with link_send_rec_answer(), then call link_take_used()
  LINK_CMD_TAKE_REFUSED,   // answer REC FAIL .slot .take
  LINK_CMD_TAKE_ANSWER,    // the ESP32's answer to a take this board sent: .ok
  LINK_CMD_REBUILD_DONE,
  LINK_CMD_REBUILD_FAIL,
  LINK_CMD_ENROL,          // record a new secret gesture for .slot and send its takes
  LINK_CMD_ENROL_STOP,     // the dashboard cancelled the enrolment
} link_cmd_t;

typedef struct {
  link_cmd_t cmd;
  int32_t slot;    // FORGET, ENROL, TAKE_*
  int take;        // TAKE_*
  int ok;          // TAKE_ANSWER
  size_t samples;  // TAKE_RECEIVED
} link_event_t;

typedef void (*link_tx_fn)(const uint8_t *data, size_t len);

/* Initializes the link module with a byte-transmit callback and resets the RX line buffer.
 * Takes are refused until link_accept_takes() gives them a buffer. */
void link_init(link_tx_fn tx_fn);

/* Resets the incoming line parser buffer. */
void link_rx_reset(void);

/* Transmits one protocol line to the ESP32. */
void link_send_match(int32_t slot);
void link_send_no_match(void);
void link_send_unsure(void);
void link_send_unlock_ok(void);
void link_send_unlock_fail(void);
void link_send_rebuild(void);
void link_send_rec_answer(int32_t slot, int take, int ok);

/* How a hold went while enrolling, for the dashboard, which otherwise hears nothing until all five agree.
 * n is the try the word is about, 1-5:
 *   TAKEN n   try n was kept            AGAIN n   that hold was no use: do try n again
 *   REDO n    try n is unlike the others: do it again
 *   COMMON n  too close to a common shape: start over from try n (1)
 *   AGREED n  the five agree and are being sent (n is the last, 5)
 *   FAILED n  the enrolment ended with nothing stored: a take refused for good, 240 s of silence or a flash
 *             failure (n is 5, as for AGREED) */
typedef enum {
  LINK_TRY_TAKEN,
  LINK_TRY_AGAIN,
  LINK_TRY_REDO,
  LINK_TRY_COMMON,
  LINK_TRY_AGREED,
  LINK_TRY_FAILED,
} link_try_t;
void link_send_try(int32_t slot, link_try_t result, int n);

/* Sends one take: the lead-in rows (btn 0), the gesture rows (btn 1), then END with their CRC. */
void link_send_take(int32_t slot, int take, const imu_sample_t *lead_in, size_t n_lead,
                    const imu_sample_t *gesture, size_t n);

/* Received takes' gesture rows go into buffer, which must stay untouched while a take is crossing or
 * held. NULL refuses every take as soon as its header arrives. */
void link_accept_takes(imu_sample_t *buffer, size_t capacity);

/* The take LINK_CMD_TAKE_RECEIVED reported is used up: the buffer may take the next one. */
void link_take_used(void);

/* Feed this where a received byte was lost (a UART error, or no room to keep it): the line it fell in
 * is then read as junk, never as another line ("FORGET 12" losing its 2 is not FORGET 1). */
#define LINK_LOST_BYTE 0xFFu

/* Feeds one received UART byte into the line parser. now_ms times a take's silence. */
link_event_t link_feed_byte(uint8_t byte, uint32_t now_ms);

/* Feeds a chunk of bytes; returns the last event other than LINK_CMD_NONE in it. */
link_event_t link_feed_bytes(const uint8_t *data, size_t len, uint32_t now_ms);

/* LINK_CMD_TAKE_REFUSED once a take crossing has been silent for TAKE_RX_TIMEOUT_MS. Call it often. */
link_event_t link_poll(uint32_t now_ms);

#ifdef USE_HAL_DRIVER
#include "stm32f4xx_hal.h"
/* Convenience initializer for STM32 HAL: binds transmission to a dedicated UART (e.g. &huart1). */
void link_init_uart(UART_HandleTypeDef *huart);
#endif

#endif /* LINK_H */
