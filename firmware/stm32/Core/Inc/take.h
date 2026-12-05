/* One enrolment take on the wire (STRUCTURE.md interface 4, ADR 0009):
 *
 *   REC <slot> <take> <rows>
 *   <rows> lines ax,ay,az,gx,gy,gz,btn: the lead-in (btn 0), then the gesture (btn 1)
 *   END <crc32>
 *
 * answered by REC OK <slot> <take> or REC FAIL <slot> <take>. <crc32> is zlib's CRC-32 over each row's
 * text plus one '\n', as 8 lowercase hex digits.
 *
 * No HAL calls, so test/test_take.c runs it on a PC. link.c feeds the receiver lines and formats the
 * sender's; main.c decides what a take is for. */
#ifndef TAKE_H
#define TAKE_H

#include <stddef.h>
#include <stdint.h>

#include "imu.h"
#include "secret.h"

#define TAKE_LEAD_IN 5                                  // lead-in rows ml/collect.py keeps, at most
#define TAKE_MAX_ROWS (TAKE_LEAD_IN + SECRET_MAX_SAMPLES)  // 605, as the ESP32's BULK_MAX_ROWS
#define TAKE_TAKES SECRET_TRIES                         // take numbers run 1-5
#define TAKE_RX_TIMEOUT_MS 3000u                        // a receiver gives up this long after the last line
#define TAKE_ANSWER_TIMEOUT_MS 10000u                   // a sender counts no answer this long after END as REC FAIL
#define TAKE_SENDS 3                                    // the first send and two resends
#define TAKE_ROW_MAX 44                                 // the longest row, 43 characters, and its '\0'

/* zlib's crc32(data, crc): start with crc 0 and feed the result back in to continue. */
uint32_t take_crc32(uint32_t crc, const void *data, size_t len);

/* Writes "ax,ay,az,gx,gy,gz,btn" without a line ending. Returns its length. */
size_t take_format_row(char out[TAKE_ROW_MAX], const imu_sample_t *s, int btn);

/* Reads one row exactly as take_format_row writes it: seven integers, int16 range, btn 0 or 1.
 * Returns 0, or -1 for anything else. */
int take_parse_row(const char *row, imu_sample_t *s, int *btn);

/* "REC <slot> <take> <rows>": 1 if line is one with slot >= 0 and take 1-5, filling the three; rows is
 * not checked here, so a receiver can still answer for a take it refuses. 0 for any other line. */
int take_parse_header(const char *line, int32_t *slot, int *take, long *rows);

/* "REC OK <slot> <take>" or "REC FAIL <slot> <take>": 1 with *ok set, else 0. */
int take_parse_answer(const char *line, int32_t *slot, int *take, int *ok);

/* ---- Receiving a take (the ESP32 sends them during a rebuild) ---- */

typedef enum
{
  TAKE_RX_IDLE,       // no take crossing
  TAKE_RX_ROWS,       // header read, rows or END to come
  TAKE_RX_HELD,       // a whole take is in the buffer until take_rx_release()
} take_rx_state_t;

typedef enum
{
  TAKE_RX_NOT_MINE,   // not part of a take: the line is someone else's
  TAKE_RX_TAKEN,      // consumed, nothing to answer yet
  TAKE_RX_RECEIVED,   // a whole, checked take is held: answer it once it is used
  TAKE_RX_REFUSED,    // the take is thrown away: answer REC FAIL for refused_slot / refused_take
} take_rx_result_t;

typedef struct
{
  take_rx_state_t state;
  imu_sample_t *samples;  // the gesture rows (btn 1) go here; the lead-in is checked, not kept
  size_t capacity;
  size_t n;               // gesture rows held
  int32_t slot;           // of the take crossing or held
  int take;
  long rows_expected;
  long rows;
  uint32_t crc;
  uint32_t last_line_ms;
  int32_t refused_slot;   // set with TAKE_RX_REFUSED
  int refused_take;
} take_rx_t;

/* samples may be NULL: every take is then refused, as soon as its header arrives. */
void take_rx_init(take_rx_t *rx, imu_sample_t *samples, size_t capacity);

/* Feeds one complete line, its line ending already removed. */
take_rx_result_t take_rx_line(take_rx_t *rx, const char *line, uint32_t now_ms);

/* TAKE_RX_REFUSED once a take has had no line for TAKE_RX_TIMEOUT_MS, else TAKE_RX_TAKEN. */
take_rx_result_t take_rx_poll(take_rx_t *rx, uint32_t now_ms);

/* The held take is used up: the buffer may take the next one. */
void take_rx_release(take_rx_t *rx);

/* ---- Sending a take (the STM32 sends them during enrolment) ---- */

typedef enum
{
  TAKE_TX_IDLE,
  TAKE_TX_SEND,     // send the take now, then call take_tx_sent()
  TAKE_TX_WAITING,  // sent, waiting for its answer
  TAKE_TX_STORED,   // REC OK: the next take may go
  TAKE_TX_FAILED,   // REC FAIL or no answer, TAKE_SENDS times: report it
} take_tx_state_t;

typedef struct
{
  take_tx_state_t state;
  int32_t slot;
  int take;
  int sends;
  uint32_t sent_ms;
} take_tx_t;

void take_tx_start(take_tx_t *tx, int32_t slot, int take);
void take_tx_sent(take_tx_t *tx, uint32_t now_ms);
/* An answer for another take is ignored: it belongs to an earlier send. */
void take_tx_answer(take_tx_t *tx, int32_t slot, int take, int ok);
/* Turns a missed answer into a resend or a failure; returns the state. */
take_tx_state_t take_tx_poll(take_tx_t *tx, uint32_t now_ms);

#endif /* TAKE_H */
