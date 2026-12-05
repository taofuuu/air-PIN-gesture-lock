#include "take.h"

#include <stdio.h>
#include <string.h>

uint32_t take_crc32(uint32_t crc, const void *data, size_t len)
{
  // Bit by bit rather than with a 1 KB table: the lock checksums at most ~40 KB at a time
  const uint8_t *p = data;
  crc = ~crc;
  while (len--)
  {
    crc ^= *p++;
    for (int bit = 0; bit < 8; bit++)
      crc = (crc >> 1) ^ (0xEDB88320u & (0u - (crc & 1u)));
  }
  return ~crc;
}

size_t take_format_row(char out[TAKE_ROW_MAX], const imu_sample_t *s, int btn)
{
  int n = snprintf(out, TAKE_ROW_MAX, "%d,%d,%d,%d,%d,%d,%d", s->ax, s->ay, s->az, s->gx, s->gy, s->gz, btn ? 1 : 0);
  return n > 0 ? (size_t)n : 0;
}

/* One decimal integer in [min, max] at *p, written the one way take_format_row writes it: an optional
 * '-', then digits without leading zeros. Leaves *p after it. */
static int parse_int(const char **p, long min, long max, long *out)
{
  const char *s = *p;
  int negative = *s == '-';
  s += negative;
  if (*s < '0' || *s > '9' || (*s == '0' && s[1] >= '0' && s[1] <= '9'))
    return -1;
  int64_t v = 0;  // long is 32 bits on the F411 and on Windows: v * 10 would overflow it first
  for (; *s >= '0' && *s <= '9'; s++)
  {
    v = v * 10 + (*s - '0');
    if (v > 2147483648LL)
      return -1;
  }
  if (negative)
    v = -v;
  if (v < min || v > max || (negative && v == 0))
    return -1;
  *out = (long)v;
  *p = s;
  return 0;
}

int take_parse_row(const char *row, imu_sample_t *s, int *btn)
{
  long v[7];
  const char *p = row;
  for (int i = 0; i < 7; i++)
  {
    if (parse_int(&p, i < 6 ? -32768 : 0, i < 6 ? 32767 : 1, &v[i]) != 0)
      return -1;
    if (*p++ != (i < 6 ? ',' : '\0'))
      return -1;
  }
  *s = (imu_sample_t){(int16_t)v[0], (int16_t)v[1], (int16_t)v[2], (int16_t)v[3], (int16_t)v[4], (int16_t)v[5]};
  *btn = (int)v[6];
  return 0;
}

int take_parse_header(const char *line, int32_t *slot, int *take, long *rows)
{
  long s, t, r;
  const char *p = line;
  if (strncmp(p, "REC ", 4) != 0)
    return 0;
  p += 4;
  if (parse_int(&p, 0, 2147483647L, &s) != 0 || *p++ != ' ' || parse_int(&p, 1, TAKE_TAKES, &t) != 0 ||
      *p++ != ' ' || parse_int(&p, 0, 2147483647L, &r) != 0 || *p != '\0')
    return 0;
  *slot = (int32_t)s;
  *take = (int)t;
  *rows = r;
  return 1;
}

int take_parse_answer(const char *line, int32_t *slot, int *take, int *ok)
{
  long s, t;
  const char *p = line;
  if (strncmp(p, "REC OK ", 7) == 0)
  {
    *ok = 1;
    p += 7;
  }
  else if (strncmp(p, "REC FAIL ", 9) == 0)
  {
    *ok = 0;
    p += 9;
  }
  else
    return 0;
  if (parse_int(&p, 0, 2147483647L, &s) != 0 || *p++ != ' ' || parse_int(&p, 1, TAKE_TAKES, &t) != 0 || *p != '\0')
    return 0;
  *slot = (int32_t)s;
  *take = (int)t;
  return 1;
}

/* "END " and exactly 8 lowercase hex digits. */
static int parse_end(const char *line, uint32_t *crc)
{
  if (strncmp(line, "END ", 4) != 0 || strlen(line) != 12)
    return 0;
  uint32_t v = 0;
  for (const char *p = line + 4; *p; p++)
  {
    if (*p >= '0' && *p <= '9')
      v = v << 4 | (uint32_t)(*p - '0');
    else if (*p >= 'a' && *p <= 'f')
      v = v << 4 | (uint32_t)(*p - 'a' + 10);
    else
      return 0;
  }
  *crc = v;
  return 1;
}

void take_rx_init(take_rx_t *rx, imu_sample_t *samples, size_t capacity)
{
  memset(rx, 0, sizeof *rx);
  rx->samples = samples;
  rx->capacity = samples != NULL ? capacity : 0;
}

static take_rx_result_t refuse(take_rx_t *rx, int32_t slot, int take)
{
  rx->refused_slot = slot;
  rx->refused_take = take;
  return TAKE_RX_REFUSED;
}

static take_rx_result_t refuse_crossing(take_rx_t *rx)
{
  rx->state = TAKE_RX_IDLE;  // the rest of its rows are then nobody's and are dropped
  return refuse(rx, rx->slot, rx->take);
}

/* A header while no take is crossing. */
static take_rx_result_t begin(take_rx_t *rx, int32_t slot, int take, long rows, uint32_t now_ms)
{
  // Refused before any row arrives, so a bad count never reaches the buffer
  if (rx->capacity == 0 || rows < 1 || rows > TAKE_MAX_ROWS)
    return refuse(rx, slot, take);
  rx->state = TAKE_RX_ROWS;
  rx->slot = slot;
  rx->take = take;
  rx->rows_expected = rows;
  rx->rows = 0;
  rx->n = 0;
  rx->crc = 0;
  rx->last_line_ms = now_ms;
  return TAKE_RX_TAKEN;
}

static take_rx_result_t row(take_rx_t *rx, const char *line)
{
  imu_sample_t s;
  int btn;
  if (rx->rows == rx->rows_expected || take_parse_row(line, &s, &btn) != 0)
    return refuse_crossing(rx);  // a row too many means END went missing
  if (btn == 1)
  {
    if (rx->n == rx->capacity)
      return refuse_crossing(rx);
    rx->samples[rx->n++] = s;
  }
  else if (rx->n > 0 || rx->rows >= TAKE_LEAD_IN)  // the lead-in comes first and is short
    return refuse_crossing(rx);
  rx->crc = take_crc32(rx->crc, line, strlen(line));
  rx->crc = take_crc32(rx->crc, "\n", 1);
  rx->rows++;
  return TAKE_RX_TAKEN;
}

take_rx_result_t take_rx_line(take_rx_t *rx, const char *line, uint32_t now_ms)
{
  int32_t slot;
  int take;
  long rows;
  int is_header = take_parse_header(line, &slot, &take, &rows);

  switch (rx->state)
  {
  case TAKE_RX_IDLE:
    return is_header ? begin(rx, slot, take, rows, now_ms) : TAKE_RX_NOT_MINE;

  case TAKE_RX_HELD:
    // The ESP32 sends a take only after REC OK, so this is a resend of one whose answer is still
    // being worked out. Refusing it keeps the held take intact; the resend's rows are dropped.
    return is_header ? refuse(rx, slot, take) : TAKE_RX_NOT_MINE;

  case TAKE_RX_ROWS:
    break;
  }

  rx->last_line_ms = now_ms;
  if (is_header)
  {
    // A new REC before END: the old take is refused and the new one starts. If the new one is refused
    // too, only the old answer can go out; the sender times out on the new one and resends it.
    take_rx_result_t result = refuse_crossing(rx);
    int32_t old_slot = rx->refused_slot;
    int old_take = rx->refused_take;
    begin(rx, slot, take, rows, now_ms);
    rx->refused_slot = old_slot;  // begin() overwrites them when it refuses the new one
    rx->refused_take = old_take;
    return result;
  }

  uint32_t crc;
  if (parse_end(line, &crc))
  {
    if (rx->rows != rx->rows_expected || crc != rx->crc)
      return refuse_crossing(rx);
    rx->state = TAKE_RX_HELD;
    return TAKE_RX_RECEIVED;
  }
  return row(rx, line);
}

take_rx_result_t take_rx_poll(take_rx_t *rx, uint32_t now_ms)
{
  if (rx->state == TAKE_RX_ROWS && now_ms - rx->last_line_ms > TAKE_RX_TIMEOUT_MS)
    return refuse_crossing(rx);
  return TAKE_RX_TAKEN;
}

void take_rx_release(take_rx_t *rx)
{
  if (rx->state == TAKE_RX_HELD)
    rx->state = TAKE_RX_IDLE;
}

void take_tx_start(take_tx_t *tx, int32_t slot, int take)
{
  *tx = (take_tx_t){TAKE_TX_SEND, slot, take, 0, 0};
}

void take_tx_sent(take_tx_t *tx, uint32_t now_ms)
{
  if (tx->state != TAKE_TX_SEND)
    return;
  tx->sends++;
  tx->sent_ms = now_ms;
  tx->state = TAKE_TX_WAITING;
}

static void missed(take_tx_t *tx)
{
  tx->state = tx->sends < TAKE_SENDS ? TAKE_TX_SEND : TAKE_TX_FAILED;
}

void take_tx_answer(take_tx_t *tx, int32_t slot, int take, int ok)
{
  if (slot != tx->slot || take != tx->take)
    return;
  // A late REC OK still means the take is stored, even if a resend was already due
  if (ok && (tx->state == TAKE_TX_WAITING || tx->state == TAKE_TX_SEND))
    tx->state = TAKE_TX_STORED;
  else if (!ok && tx->state == TAKE_TX_WAITING)
    missed(tx);
}

take_tx_state_t take_tx_poll(take_tx_t *tx, uint32_t now_ms)
{
  if (tx->state == TAKE_TX_WAITING && now_ms - tx->sent_ms >= TAKE_ANSWER_TIMEOUT_MS)
    missed(tx);
  return tx->state;
}
