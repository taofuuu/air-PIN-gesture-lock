/*
 * Interface 4 bulk transfer framing, CRC-32, retired-slot parser, and streaming
 * rebuild JSON parser for the ESP32 bridge (STRUCTURE.md interfaces 4 & 5,
 * ADRs 0009, 0011, 0012; issue #63).
 *
 * Pure C (C++ compatible) with no Arduino headers, so firmware/esp32/test/test_bulk_transfer.c
 * compiles and exercises every state transition on a PC with gcc and g++.
 */
#ifndef BULK_TRANSFER_H
#define BULK_TRANSFER_H

#include <stddef.h>
#include <stdint.h>
#include <string.h>

#define BULK_CSV_HEADER        "ax,ay,az,gx,gy,gz,btn"
#define BULK_CSV_HEADER_LEN    21U
#define BULK_MAX_TAKES         5
#define BULK_MAX_ROWS          605 /* 5 lead-in + 600 gesture rows (6 s @ 100 Hz) */
#define BULK_LINE_MAX          64U
/* One whole 6-second take (max 43-char row + '\n') plus prepended CSV header + NUL */
#define BULK_TAKE_BUF_SIZE     (BULK_CSV_HEADER_LEN + 1U + (size_t)BULK_MAX_ROWS * 44U + 16U)

#define BULK_RX_TIMEOUT_MS     3000U  /* STRUCTURE.md: REC FAIL if no END within 3 s of previous line */
#define BULK_ACK_TIMEOUT_MS    10000U /* STRUCTURE.md: treat no answer within 10 s of END as REC FAIL */
#define BULK_MAX_RETRIES       2      /* STRUCTURE.md: resend a failed take up to twice */

/* ---- IEEE 802.3 / zlib CRC-32 ---- */

static inline uint32_t bulk_crc32_init(void)
{
  return 0xFFFFFFFFU;
}

static inline uint32_t bulk_crc32_update(uint32_t crc, const void *data, size_t len)
{
  const uint8_t *p = (const uint8_t *)data;
  for (size_t i = 0; i < len; i++)
  {
    crc ^= (uint32_t)p[i];
    for (int b = 0; b < 8; b++)
    {
      if (crc & 1U)
      {
        crc = (crc >> 1) ^ 0xEDB88320U;
      }
      else
      {
        crc >>= 1;
      }
    }
  }
  return crc;
}

static inline uint32_t bulk_crc32_final(uint32_t crc)
{
  return crc ^ 0xFFFFFFFFU;
}

/* ---- Strict numeric and protocol line parsers ---- */

/* Parses a non-negative base-10 integer within [0, max_val] from [start, end). Returns 1 on success. */
static inline int bulk_parse_uint_span(const char *start, const char *end, int32_t max_val, int32_t *out)
{
  if (start >= end)
  {
    return 0;
  }
  int64_t val = 0;
  for (const char *p = start; p < end; p++)
  {
    if (*p < '0' || *p > '9')
    {
      return 0;
    }
    val = val * 10 + (*p - '0');
    if (val > (int64_t)max_val)
    {
      return 0;
    }
  }
  *out = (int32_t)val;
  return 1;
}

/* Parses a signed int16 [-32768, 32767] from [start, end). Returns 1 on success. */
static inline int bulk_parse_int16_span(const char *start, const char *end, int32_t *out)
{
  if (start >= end)
  {
    return 0;
  }
  int neg = 0;
  const char *p = start;
  if (*p == '-')
  {
    neg = 1;
    p++;
  }
  if (p >= end)
  {
    return 0;
  }
  int64_t val = 0;
  for (; p < end; p++)
  {
    if (*p < '0' || *p > '9')
    {
      return 0;
    }
    val = val * 10 + (*p - '0');
    if (val > 32768)
    {
      return 0;
    }
  }
  if (neg)
  {
    val = -val;
  }
  if (val < -32768 || val > 32767)
  {
    return 0;
  }
  *out = (int32_t)val;
  return 1;
}

/* Returns 1 iff line is seven int16 CSV values with btn (col 7) in {0, 1}. */
static inline int bulk_validate_csv_row(const char *line)
{
  if (line == NULL)
  {
    return 0;
  }
  const char *p = line;
  for (int col = 0; col < 7; col++)
  {
    const char *sep = strchr(p, ',');
    const char *end = NULL;
    if (col < 6)
    {
      if (sep == NULL)
      {
        return 0;
      }
      end = sep;
    }
    else
    {
      if (sep != NULL)
      {
        return 0;
      }
      end = p + strlen(p);
    }

    int32_t v = 0;
    if (!bulk_parse_int16_span(p, end, &v))
    {
      return 0;
    }
    if (col == 6 && v != 0 && v != 1)
    {
      return 0;
    }
    p = (col < 6) ? (sep + 1) : end;
  }
  return 1;
}

/*
 * Parses "REC <slot> <take> <rows>".
 * Returns:
 *   1 if valid (slot >= 0, 1 <= take <= BULK_MAX_TAKES, 1 <= rows <= BULK_MAX_ROWS)
 *  -1 if it starts with "REC " with parseable slot/take but out-of-range rows/take (so caller can
 *     immediately answer REC FAIL <slot> <take> before any row arrives)
 *   0 if not a REC header line
 */
static inline int bulk_parse_rec_header(const char *line, int32_t *slot_out, int *take_out, int *rows_out)
{
  if (line == NULL || strncmp(line, "REC ", 4) != 0)
  {
    return 0;
  }
  const char *p1 = line + 4;
  const char *s1 = strchr(p1, ' ');
  if (s1 == NULL)
  {
    return 0;
  }
  const char *p2 = s1 + 1;
  const char *s2 = strchr(p2, ' ');
  if (s2 == NULL)
  {
    return 0;
  }
  const char *p3 = s2 + 1;
  if (strchr(p3, ' ') != NULL)
  {
    return 0;
  }

  int32_t slot = 0;
  int32_t take = 0;
  int32_t rows = 0;
  if (!bulk_parse_uint_span(p1, s1, 1000000, &slot) ||
      !bulk_parse_uint_span(p2, s2, 1000000, &take))
  {
    return 0;
  }
  *slot_out = slot;
  *take_out = (int)take;

  if (!bulk_parse_uint_span(p3, p3 + strlen(p3), 1000000, &rows))
  {
    return -1;
  }
  *rows_out = (int)rows;
  if (take < 1 || take > BULK_MAX_TAKES || rows < 1 || rows > BULK_MAX_ROWS)
  {
    return -1;
  }
  return 1;
}

/* Parses "END <8 lowercase hex digits>". Returns 1 on success. */
static inline int bulk_parse_end_line(const char *line, uint32_t *crc32_out)
{
  if (line == NULL || strncmp(line, "END ", 4) != 0)
  {
    return 0;
  }
  const char *hex = line + 4;
  if (strlen(hex) != 8)
  {
    return 0;
  }
  uint32_t val = 0;
  for (int i = 0; i < 8; i++)
  {
    char c = hex[i];
    uint32_t nib = 0;
    if (c >= '0' && c <= '9')
    {
      nib = (uint32_t)(c - '0');
    }
    else if (c >= 'a' && c <= 'f')
    {
      nib = (uint32_t)(10 + (c - 'a'));
    }
    else
    {
      return 0;
    }
    val = (val << 4) | nib;
  }
  *crc32_out = val;
  return 1;
}

/* Parses "REC OK <slot> <take>" or "REC FAIL <slot> <take>". Returns 1 on match. */
static inline int bulk_parse_rec_ack(const char *line, int32_t *slot_out, int *take_out, int *is_ok_out)
{
  if (line == NULL)
  {
    return 0;
  }
  const char *p = NULL;
  int ok = 0;
  if (strncmp(line, "REC OK ", 7) == 0)
  {
    p = line + 7;
    ok = 1;
  }
  else if (strncmp(line, "REC FAIL ", 9) == 0)
  {
    p = line + 9;
    ok = 0;
  }
  else
  {
    return 0;
  }

  const char *sp = strchr(p, ' ');
  if (sp == NULL || strchr(sp + 1, ' ') != NULL)
  {
    return 0;
  }
  int32_t slot = 0;
  int32_t take = 0;
  if (!bulk_parse_uint_span(p, sp, 1000000, &slot) ||
      !bulk_parse_uint_span(sp + 1, sp + 1 + strlen(sp + 1), BULK_MAX_TAKES, &take) ||
      take < 1)
  {
    return 0;
  }
  *slot_out = slot;
  *take_out = (int)take;
  *is_ok_out = ok;
  return 1;
}

/* ---- BulkReceiver: STM32 -> ESP32 upload state machine ---- */

typedef enum
{
  BULK_RX_IDLE = 0,
  BULK_RX_RECEIVING = 1
} BulkRxState;

typedef enum
{
  BULK_RX_NOT_BULK = 0,   /* Line is not part of a bulk transfer */
  BULK_RX_IN_PROGRESS,    /* Valid header or row accepted; waiting for more */
  BULK_RX_COMPLETE,       /* END matched row count & CRC; buf holds header+rows ready for PUT */
  BULK_RX_FAIL            /* Transfer failed; caller should answer REC FAIL <fail_slot> <fail_take> */
} BulkRxResult;

typedef struct
{
  BulkRxState state;
  char *buf;
  size_t buf_cap;
  size_t buf_len;
  int32_t slot;
  int take;
  int expected_rows;
  int rows_received;
  uint32_t crc;
  uint32_t last_activity_ms;
  int invalid;
  /* Filled when BULK_RX_COMPLETE or BULK_RX_FAIL is returned */
  int32_t result_slot;
  int result_take;
} BulkReceiver;

static inline void bulk_rx_init(BulkReceiver *rx, char *buf, size_t buf_cap)
{
  rx->state = BULK_RX_IDLE;
  rx->buf = buf;
  rx->buf_cap = buf_cap;
  rx->buf_len = 0;
  rx->slot = 0;
  rx->take = 0;
  rx->expected_rows = 0;
  rx->rows_received = 0;
  rx->crc = 0;
  rx->last_activity_ms = 0;
  rx->invalid = 0;
  rx->result_slot = 0;
  rx->result_take = 0;
}

static inline int bulk_rx_is_active(const BulkReceiver *rx)
{
  return rx->state == BULK_RX_RECEIVING;
}

static inline void bulk_rx_mark_invalid(BulkReceiver *rx, uint32_t now_ms)
{
  if (rx->state == BULK_RX_RECEIVING)
  {
    rx->invalid = 1;
    rx->last_activity_ms = now_ms;
  }
}

/* Checks for the 3-second inter-line timeout. Returns 1 if timed out (sets result_slot/take). */
static inline int bulk_rx_check_timeout(BulkReceiver *rx, uint32_t now_ms)
{
  if (rx->state != BULK_RX_RECEIVING)
  {
    return 0;
  }
  if ((now_ms - rx->last_activity_ms) <= BULK_RX_TIMEOUT_MS)
  {
    return 0;
  }
  rx->result_slot = rx->slot;
  rx->result_take = rx->take;
  rx->state = BULK_RX_IDLE;
  rx->buf_len = 0;
  return 1;
}

/* Feeds one trimmed line from the STM32 into the bulk receiver. */
static inline BulkRxResult bulk_rx_feed_line(BulkReceiver *rx, const char *line, uint32_t now_ms)
{
  if (rx->state == BULK_RX_IDLE)
  {
    if (strncmp(line, "REC ", 4) != 0)
    {
      return BULK_RX_NOT_BULK;
    }
    /* Ignore REC OK / REC FAIL acknowledgements (handled separately during rebuild TX) */
    if (strncmp(line, "REC OK ", 7) == 0 || strncmp(line, "REC FAIL ", 9) == 0)
    {
      return BULK_RX_NOT_BULK;
    }
    int32_t slot = 0;
    int take = 0;
    int rows = 0;
    int rc = bulk_parse_rec_header(line, &slot, &take, &rows);
    if (rc == 0)
    {
      return BULK_RX_NOT_BULK;
    }
    if (rc < 0 || rx->buf == NULL || rx->buf_cap < BULK_CSV_HEADER_LEN + 2U)
    {
      rx->result_slot = slot;
      rx->result_take = take;
      return BULK_RX_FAIL;
    }

    /* Prepend CSV header so buf is ready to PUT straight to /api/device/enrolment-recordings */
    memcpy(rx->buf, BULK_CSV_HEADER "\n", BULK_CSV_HEADER_LEN + 1U);
    rx->buf_len = BULK_CSV_HEADER_LEN + 1U;
    rx->buf[rx->buf_len] = '\0';
    rx->slot = slot;
    rx->take = take;
    rx->expected_rows = rows;
    rx->rows_received = 0;
    rx->crc = bulk_crc32_init();
    rx->last_activity_ms = now_ms;
    rx->invalid = 0;
    rx->state = BULK_RX_RECEIVING;
    return BULK_RX_IN_PROGRESS;
  }

  /* Currently receiving a take */
  rx->last_activity_ms = now_ms;

  /* A new REC before END aborts and fails the current take (STRUCTURE.md) */
  if (strncmp(line, "REC ", 4) == 0)
  {
    rx->result_slot = rx->slot;
    rx->result_take = rx->take;
    rx->state = BULK_RX_IDLE;
    rx->buf_len = 0;
    return BULK_RX_FAIL;
  }

  if (strncmp(line, "END ", 4) == 0)
  {
    uint32_t expected_crc = 0;
    int end_ok = bulk_parse_end_line(line, &expected_crc);
    uint32_t actual_crc = bulk_crc32_final(rx->crc);
    rx->result_slot = rx->slot;
    rx->result_take = rx->take;
    rx->state = BULK_RX_IDLE;

    if (!end_ok || rx->invalid || rx->rows_received != rx->expected_rows || actual_crc != expected_crc)
    {
      rx->buf_len = 0;
      return BULK_RX_FAIL;
    }
    rx->buf[rx->buf_len] = '\0';
    return BULK_RX_COMPLETE;
  }

  /* Data row */
  if (rx->invalid)
  {
    return BULK_RX_IN_PROGRESS;
  }

  size_t line_len = strlen(line);
  if (rx->rows_received >= rx->expected_rows ||
      !bulk_validate_csv_row(line) ||
      rx->buf_len + line_len + 2U > rx->buf_cap)
  {
    rx->invalid = 1;
    return BULK_RX_IN_PROGRESS;
  }

  memcpy(rx->buf + rx->buf_len, line, line_len);
  rx->buf_len += line_len;
  rx->buf[rx->buf_len++] = '\n';
  rx->buf[rx->buf_len] = '\0';
  rx->crc = bulk_crc32_update(rx->crc, line, line_len);
  rx->crc = bulk_crc32_update(rx->crc, "\n", 1U);
  rx->rows_received++;
  return BULK_RX_IN_PROGRESS;
}

/* ---- Rebuild TX preparation: strip CSV header, validate rows, compute zlib CRC-32 ---- */

/*
 * Converts a backend CSV recording (with "ax,ay,az,gx,gy,gz,btn" header and \r\n or \n)
 * into headerless \n-terminated data rows for Interface 4, computing row count and zlib CRC-32.
 * Safe to run in-place (out_buf == csv_in) because stripping the header and \r never grows the data.
 * Returns 0 on success, -1 if invalid or exceeds BULK_MAX_ROWS / out_cap.
 */
static inline int bulk_prepare_tx_take(
    const char *csv_in,
    size_t csv_len,
    char *out_buf,
    size_t out_cap,
    size_t *out_len,
    int *out_rows,
    uint32_t *out_crc32)
{
  if (csv_in == NULL || out_buf == NULL || out_len == NULL || out_rows == NULL || out_crc32 == NULL)
  {
    return -1;
  }

  size_t pos = 0;
  /* Extract first line and confirm it equals BULK_CSV_HEADER */
  size_t line_start = pos;
  while (pos < csv_len && csv_in[pos] != '\n' && csv_in[pos] != '\r')
  {
    pos++;
  }
  size_t hdr_len = pos - line_start;
  if (hdr_len != BULK_CSV_HEADER_LEN || memcmp(csv_in + line_start, BULK_CSV_HEADER, BULK_CSV_HEADER_LEN) != 0)
  {
    return -1;
  }
  if (pos < csv_len && csv_in[pos] == '\r')
  {
    pos++;
  }
  if (pos < csv_len && csv_in[pos] == '\n')
  {
    pos++;
  }

  size_t wpos = 0;
  int rows = 0;
  uint32_t crc = bulk_crc32_init();
  char row_copy[BULK_LINE_MAX];

  while (pos < csv_len)
  {
    line_start = pos;
    while (pos < csv_len && csv_in[pos] != '\n' && csv_in[pos] != '\r')
    {
      pos++;
    }
    size_t rlen = pos - line_start;
    if (pos < csv_len && csv_in[pos] == '\r')
    {
      pos++;
    }
    if (pos < csv_len && csv_in[pos] == '\n')
    {
      pos++;
    }
    if (rlen == 0)
    {
      continue;
    }
    if (rlen >= sizeof(row_copy) || rows >= BULK_MAX_ROWS || wpos + rlen + 2U > out_cap)
    {
      return -1;
    }

    memcpy(row_copy, csv_in + line_start, rlen);
    row_copy[rlen] = '\0';
    if (!bulk_validate_csv_row(row_copy))
    {
      return -1;
    }

    memmove(out_buf + wpos, row_copy, rlen);
    wpos += rlen;
    out_buf[wpos++] = '\n';
    crc = bulk_crc32_update(crc, row_copy, rlen);
    crc = bulk_crc32_update(crc, "\n", 1U);
    rows++;
  }

  if (rows < 1)
  {
    return -1;
  }
  out_buf[wpos] = '\0';
  *out_len = wpos;
  *out_rows = rows;
  *out_crc32 = bulk_crc32_final(crc);
  return 0;
}

/* ---- ADR 0012: wand/retired direct payload parser ---- */

typedef void (*bulk_slot_cb)(int32_t slot, void *ctx);

/*
 * Reads space-separated retired slot integers directly from an MQTT payload
 * (without copying into a 64-byte buffer). Calls cb(slot, ctx) for each valid non-negative slot.
 * Returns the number of valid slots emitted.
 */
static inline int bulk_parse_retired_slots(
    const uint8_t *payload,
    size_t length,
    bulk_slot_cb cb,
    void *ctx)
{
  if (payload == NULL || length == 0 || cb == NULL)
  {
    return 0;
  }
  int emitted = 0;
  size_t i = 0;
  while (i < length)
  {
    while (i < length && (payload[i] == ' ' || payload[i] == '\t' || payload[i] == '\r' || payload[i] == '\n'))
    {
      i++;
    }
    if (i >= length)
    {
      break;
    }
    size_t start = i;
    while (i < length && payload[i] != ' ' && payload[i] != '\t' && payload[i] != '\r' && payload[i] != '\n')
    {
      i++;
    }
    int32_t slot = 0;
    if (bulk_parse_uint_span((const char *)(payload + start), (const char *)(payload + i), 1000000, &slot))
    {
      cb(slot, ctx);
      emitted++;
    }
  }
  return emitted;
}

/* ---- Pending downward commands (held while a take is crossing ESP32 -> STM32) ---- */

#define BULK_PENDING_CMD_CAP 32

typedef struct
{
  char lines[BULK_PENDING_CMD_CAP][24];
  size_t head;
  size_t count;
} PendingDownwardCmds;

static inline void pending_cmds_init(PendingDownwardCmds *q)
{
  q->head = 0;
  q->count = 0;
}

static inline int pending_cmds_push(PendingDownwardCmds *q, const char *line)
{
  if (line == NULL || q->count >= BULK_PENDING_CMD_CAP)
  {
    return 0;
  }
  size_t idx = (q->head + q->count) % BULK_PENDING_CMD_CAP;
  size_t len = strlen(line);
  if (len >= sizeof(q->lines[idx]))
  {
    len = sizeof(q->lines[idx]) - 1U;
  }
  memcpy(q->lines[idx], line, len);
  q->lines[idx][len] = '\0';
  q->count++;
  return 1;
}

static inline const char *pending_cmds_peek(const PendingDownwardCmds *q)
{
  return q->count == 0 ? NULL : q->lines[q->head];
}

static inline void pending_cmds_pop(PendingDownwardCmds *q)
{
  if (q->count == 0)
  {
    return;
  }
  q->head = (q->head + 1U) % BULK_PENDING_CMD_CAP;
  q->count--;
}

/* ---- Streaming JSON parser for GET /api/device/enrolment-recordings ----
 *
 * Parses:  [{"slot": <int>, "recordings": ["<csv>", ...]}, ...]
 * Byte-by-byte into ONE shared take buffer, firing on_take for each recording
 * as soon as its closing quote arrives (never holding more than one take in RAM).
 */

typedef int (*bulk_download_take_cb)(
    int32_t slot,
    int take_1based,
    char *csv_buf,
    size_t csv_len,
    void *ctx);

typedef enum
{
  EJS_ROOT_EXPECT_OPEN = 0,
  EJS_ARRAY_NEXT_OR_END,
  EJS_OBJ_KEY_OR_END,
  EJS_KEY_STR,
  EJS_KEY_ESC,
  EJS_EXPECT_COLON,
  EJS_EXPECT_SLOT_NUM,
  EJS_IN_SLOT_NUM,
  EJS_EXPECT_RECS_OPEN,
  EJS_RECS_NEXT_OR_END,
  EJS_REC_STR,
  EJS_REC_ESC,
  EJS_REC_UNICODE,
  EJS_OBJ_AFTER_VAL,
  EJS_DONE,
  EJS_ERROR
} EnrolmentJsonState;

typedef struct
{
  EnrolmentJsonState state;
  char *take_buf;
  size_t take_cap;
  size_t take_len;
  char key_buf[24];
  size_t key_len;
  int32_t current_slot;
  int has_slot;
  int take_index;
  int unicode_left;
  uint16_t unicode_val;
  bulk_download_take_cb on_take;
  void *ctx;
  int total_takes;
} EnrolmentJsonStream;

static inline void ejs_init(
    EnrolmentJsonStream *s,
    char *take_buf,
    size_t take_cap,
    bulk_download_take_cb on_take,
    void *ctx)
{
  s->state = EJS_ROOT_EXPECT_OPEN;
  s->take_buf = take_buf;
  s->take_cap = take_cap;
  s->take_len = 0;
  s->key_len = 0;
  s->current_slot = -1;
  s->has_slot = 0;
  s->take_index = 0;
  s->unicode_left = 0;
  s->unicode_val = 0;
  s->on_take = on_take;
  s->ctx = ctx;
  s->total_takes = 0;
}

static inline int ejs_is_ws(char c)
{
  return c == ' ' || c == '\t' || c == '\r' || c == '\n';
}

static inline int ejs_append_take_char(EnrolmentJsonStream *s, char c)
{
  if (s->take_len + 1U >= s->take_cap)
  {
    s->state = EJS_ERROR;
    return -1;
  }
  s->take_buf[s->take_len++] = c;
  return 0;
}

/* Feeds one byte from the HTTPS response stream. Returns 0 on ok, -1 on syntax/buffer/callback error. */
static inline int ejs_feed_byte(EnrolmentJsonStream *s, char c)
{
  if (s->state == EJS_ERROR)
  {
    return -1;
  }

  switch (s->state)
  {
  case EJS_ROOT_EXPECT_OPEN:
    if (ejs_is_ws(c))
      return 0;
    if (c == '[')
    {
      s->state = EJS_ARRAY_NEXT_OR_END;
      return 0;
    }
    s->state = EJS_ERROR;
    return -1;

  case EJS_ARRAY_NEXT_OR_END:
    if (ejs_is_ws(c) || c == ',')
      return 0;
    if (c == ']')
    {
      s->state = EJS_DONE;
      return 0;
    }
    if (c == '{')
    {
      s->has_slot = 0;
      s->current_slot = -1;
      s->take_index = 0;
      s->state = EJS_OBJ_KEY_OR_END;
      return 0;
    }
    s->state = EJS_ERROR;
    return -1;

  case EJS_OBJ_KEY_OR_END:
    if (ejs_is_ws(c))
      return 0;
    if (c == '}')
    {
      s->state = EJS_ARRAY_NEXT_OR_END;
      return 0;
    }
    if (c == '"')
    {
      s->key_len = 0;
      s->state = EJS_KEY_STR;
      return 0;
    }
    s->state = EJS_ERROR;
    return -1;

  case EJS_KEY_STR:
    if (c == '\\')
    {
      s->state = EJS_KEY_ESC;
      return 0;
    }
    if (c == '"')
    {
      s->key_buf[s->key_len] = '\0';
      s->state = EJS_EXPECT_COLON;
      return 0;
    }
    if (s->key_len + 1U < sizeof(s->key_buf))
    {
      s->key_buf[s->key_len++] = c;
    }
    return 0;

  case EJS_KEY_ESC:
    if (s->key_len + 1U < sizeof(s->key_buf))
    {
      s->key_buf[s->key_len++] = c;
    }
    s->state = EJS_KEY_STR;
    return 0;

  case EJS_EXPECT_COLON:
    if (ejs_is_ws(c))
      return 0;
    if (c != ':')
    {
      s->state = EJS_ERROR;
      return -1;
    }
    if (strcmp(s->key_buf, "slot") == 0)
    {
      s->current_slot = 0;
      s->state = EJS_EXPECT_SLOT_NUM;
      return 0;
    }
    if (strcmp(s->key_buf, "recordings") == 0)
    {
      if (!s->has_slot)
      {
        s->state = EJS_ERROR;
        return -1;
      }
      s->take_index = 0;
      s->state = EJS_EXPECT_RECS_OPEN;
      return 0;
    }
    s->state = EJS_ERROR;
    return -1;

  case EJS_EXPECT_SLOT_NUM:
    if (ejs_is_ws(c))
      return 0;
    if (c >= '0' && c <= '9')
    {
      s->current_slot = (int32_t)(c - '0');
      s->has_slot = 1;
      s->state = EJS_IN_SLOT_NUM;
      return 0;
    }
    s->state = EJS_ERROR;
    return -1;

  case EJS_IN_SLOT_NUM:
    if (c >= '0' && c <= '9')
    {
      if (s->current_slot > 100000)
      {
        s->state = EJS_ERROR;
        return -1;
      }
      s->current_slot = s->current_slot * 10 + (int32_t)(c - '0');
      return 0;
    }
    if (ejs_is_ws(c))
    {
      s->state = EJS_OBJ_AFTER_VAL;
      return 0;
    }
    if (c == ',')
    {
      s->state = EJS_OBJ_KEY_OR_END;
      return 0;
    }
    if (c == '}')
    {
      s->state = EJS_ARRAY_NEXT_OR_END;
      return 0;
    }
    s->state = EJS_ERROR;
    return -1;

  case EJS_EXPECT_RECS_OPEN:
    if (ejs_is_ws(c))
      return 0;
    if (c == '[')
    {
      s->state = EJS_RECS_NEXT_OR_END;
      return 0;
    }
    s->state = EJS_ERROR;
    return -1;

  case EJS_RECS_NEXT_OR_END:
    if (ejs_is_ws(c) || c == ',')
      return 0;
    if (c == ']')
    {
      s->state = EJS_OBJ_AFTER_VAL;
      return 0;
    }
    if (c == '"')
    {
      s->take_len = 0;
      s->state = EJS_REC_STR;
      return 0;
    }
    s->state = EJS_ERROR;
    return -1;

  case EJS_REC_STR:
    if (c == '\\')
    {
      s->state = EJS_REC_ESC;
      return 0;
    }
    if (c == '"')
    {
      s->take_buf[s->take_len] = '\0';
      s->take_index++;
      s->total_takes++;
      if (s->on_take != NULL)
      {
        int cb_rc = s->on_take(s->current_slot, s->take_index, s->take_buf, s->take_len, s->ctx);
        if (cb_rc != 0)
        {
          s->state = EJS_ERROR;
          return -1;
        }
      }
      s->state = EJS_RECS_NEXT_OR_END;
      return 0;
    }
    return ejs_append_take_char(s, c);

  case EJS_REC_ESC:
    if (c == 'n')
    {
      s->state = EJS_REC_STR;
      return ejs_append_take_char(s, '\n');
    }
    if (c == 'r')
    {
      s->state = EJS_REC_STR;
      return ejs_append_take_char(s, '\r');
    }
    if (c == 't')
    {
      s->state = EJS_REC_STR;
      return ejs_append_take_char(s, '\t');
    }
    if (c == '"' || c == '\\' || c == '/')
    {
      s->state = EJS_REC_STR;
      return ejs_append_take_char(s, c);
    }
    if (c == 'u')
    {
      s->unicode_left = 4;
      s->unicode_val = 0;
      s->state = EJS_REC_UNICODE;
      return 0;
    }
    s->state = EJS_ERROR;
    return -1;

  case EJS_REC_UNICODE:
  {
    uint16_t nib = 0;
    if (c >= '0' && c <= '9')
      nib = (uint16_t)(c - '0');
    else if (c >= 'a' && c <= 'f')
      nib = (uint16_t)(10 + (c - 'a'));
    else if (c >= 'A' && c <= 'F')
      nib = (uint16_t)(10 + (c - 'A'));
    else
    {
      s->state = EJS_ERROR;
      return -1;
    }
    s->unicode_val = (uint16_t)((s->unicode_val << 4) | nib);
    s->unicode_left--;
    if (s->unicode_left == 0)
    {
      if (s->unicode_val > 0x7FU)
      {
        s->state = EJS_ERROR;
        return -1;
      }
      s->state = EJS_REC_STR;
      return ejs_append_take_char(s, (char)s->unicode_val);
    }
    return 0;
  }

  case EJS_OBJ_AFTER_VAL:
    if (ejs_is_ws(c))
      return 0;
    if (c == ',')
    {
      s->state = EJS_OBJ_KEY_OR_END;
      return 0;
    }
    if (c == '}')
    {
      s->state = EJS_ARRAY_NEXT_OR_END;
      return 0;
    }
    s->state = EJS_ERROR;
    return -1;

  case EJS_DONE:
    if (ejs_is_ws(c))
      return 0;
    s->state = EJS_ERROR;
    return -1;

  case EJS_ERROR:
  default:
    return -1;
  }
}

static inline int ejs_is_done(const EnrolmentJsonStream *s)
{
  return s->state == EJS_DONE;
}

#endif /* BULK_TRANSFER_H */
