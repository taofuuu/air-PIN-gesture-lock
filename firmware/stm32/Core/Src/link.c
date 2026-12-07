#include "link.h"

#include <stdio.h>
#include <string.h>

#include "take.h"

#define LINK_RX_BUF_SIZE 64  // the longest line, a 43-character row, fits
#define LINK_TX_BUF_SIZE 32

static link_tx_fn g_tx_fn = NULL;
static char g_rx_buf[LINK_RX_BUF_SIZE];
static size_t g_rx_len = 0;
static int g_rx_overflow = 0;
static take_rx_t g_take_rx;

#ifdef USE_HAL_DRIVER
static UART_HandleTypeDef *g_huart = NULL;

static void hal_uart_tx(const uint8_t *data, size_t len)
{
  if (g_huart != NULL && len > 0)
  {
    HAL_UART_Transmit(g_huart, (uint8_t *)data, (uint16_t)len, 100);
  }
}

void link_init_uart(UART_HandleTypeDef *huart)
{
  g_huart = huart;
  link_init(hal_uart_tx);
}
#endif

void link_init(link_tx_fn tx_fn)
{
  g_tx_fn = tx_fn;
  link_rx_reset();
  take_rx_init(&g_take_rx, NULL, 0);
}

void link_rx_reset(void)
{
  g_rx_len = 0;
  g_rx_overflow = 0;
}

static void send_line(const char *line)
{
  if (g_tx_fn == NULL || line == NULL)
  {
    return;
  }
  g_tx_fn((const uint8_t *)line, strlen(line));
}

void link_send_match(int32_t slot)
{
  char buf[LINK_TX_BUF_SIZE];
  int n = snprintf(buf, sizeof(buf), "MATCH %ld\n", (long)slot);
  if (n > 0 && (size_t)n < sizeof(buf) && g_tx_fn != NULL)
  {
    g_tx_fn((const uint8_t *)buf, (size_t)n);
  }
}

void link_send_no_match(void)
{
  send_line("NO MATCH\n");
}

void link_send_unsure(void)
{
  send_line("UNSURE\n");
}

void link_send_unlock_ok(void)
{
  send_line("UNLOCK OK\n");
}

void link_send_unlock_fail(void)
{
  send_line("UNLOCK FAIL\n");
}

void link_send_rebuild(void)
{
  send_line("REBUILD\n");
}

void link_send_try(int32_t slot, link_try_t result, int n)
{
  static const char *const words[] = {
      [LINK_TRY_TAKEN] = "TAKEN",
      [LINK_TRY_AGAIN] = "AGAIN",
      [LINK_TRY_REDO] = "REDO",
      [LINK_TRY_COMMON] = "COMMON",
      [LINK_TRY_AGREED] = "AGREED",
      [LINK_TRY_FAILED] = "FAILED",
  };
  char buf[LINK_TX_BUF_SIZE];
  int len = snprintf(buf, sizeof(buf), "TRY %ld %s %d\n", (long)slot, words[result], n);
  if (len > 0 && (size_t)len < sizeof(buf) && g_tx_fn != NULL)
  {
    g_tx_fn((const uint8_t *)buf, (size_t)len);
  }
}

void link_send_rec_answer(int32_t slot, int take, int ok)
{
  char buf[LINK_TX_BUF_SIZE];
  int n = snprintf(buf, sizeof(buf), "REC %s %ld %d\n", ok ? "OK" : "FAIL", (long)slot, take);
  if (n > 0 && (size_t)n < sizeof(buf) && g_tx_fn != NULL)
  {
    g_tx_fn((const uint8_t *)buf, (size_t)n);
  }
}

static uint32_t send_row(uint32_t crc, const imu_sample_t *s, int btn)
{
  char row[TAKE_ROW_MAX + 1];
  size_t n = take_format_row(row, s, btn);
  row[n++] = '\n';  // the CRC covers each row and one '\n'
  if (g_tx_fn != NULL)
  {
    g_tx_fn((const uint8_t *)row, n);
  }
  return take_crc32(crc, row, n);
}

void link_send_take(int32_t slot, int take, const imu_sample_t *lead_in, size_t n_lead,
                    const imu_sample_t *gesture, size_t n)
{
  char buf[LINK_TX_BUF_SIZE];
  snprintf(buf, sizeof(buf), "REC %ld %d %u\n", (long)slot, take, (unsigned)(n_lead + n));
  send_line(buf);
  uint32_t crc = 0;
  for (size_t i = 0; i < n_lead; i++)
  {
    crc = send_row(crc, &lead_in[i], 0);
  }
  for (size_t i = 0; i < n; i++)
  {
    crc = send_row(crc, &gesture[i], 1);
  }
  snprintf(buf, sizeof(buf), "END %08lx\n", (unsigned long)crc);
  send_line(buf);
}

void link_accept_takes(imu_sample_t *buffer, size_t capacity)
{
  take_rx_init(&g_take_rx, buffer, capacity);
}

void link_take_used(void)
{
  take_rx_release(&g_take_rx);
}

static link_event_t take_event(take_rx_result_t result)
{
  link_event_t ev = {LINK_CMD_NONE, 0, 0, 0, 0};
  if (result == TAKE_RX_RECEIVED)
  {
    ev = (link_event_t){LINK_CMD_TAKE_RECEIVED, g_take_rx.slot, g_take_rx.take, 0, g_take_rx.n};
  }
  else if (result == TAKE_RX_REFUSED)
  {
    ev = (link_event_t){LINK_CMD_TAKE_REFUSED, g_take_rx.refused_slot, g_take_rx.refused_take, 0, 0};
  }
  return ev;
}

/* "<word> <slot>", such as "FORGET 12": the slot a plain non-negative int32, as ADR 0008's slots are. */
static int parse_slot_line(const char *line, const char *word, int32_t *slot)
{
  size_t n = strlen(word);
  const char *p = line + n + 1;
  if (strncmp(line, word, n) != 0 || line[n] != ' ' || *p < '0' || *p > '9' || (*p == '0' && p[1] != '\0'))
  {
    return 0;
  }
  int64_t v = 0;
  for (; *p >= '0' && *p <= '9'; p++)
  {
    v = v * 10 + (*p - '0');
    if (v > 2147483647)
    {
      return 0;
    }
  }
  if (*p != '\0')
  {
    return 0;
  }
  *slot = (int32_t)v;
  return 1;
}

static link_event_t parse_completed_line(uint32_t now_ms)
{
  /* Trim trailing CR/spaces/tabs */
  while (g_rx_len > 0 &&
         (g_rx_buf[g_rx_len - 1] == '\r' ||
          g_rx_buf[g_rx_len - 1] == ' ' ||
          g_rx_buf[g_rx_len - 1] == '\t'))
  {
    g_rx_len--;
  }
  g_rx_buf[g_rx_len] = '\0';

  // An overlong line is never a valid one, but in the middle of a take it still refuses the take
  const char *line = g_rx_overflow ? "!" : g_rx_buf;
  link_event_t ev = take_event(take_rx_line(&g_take_rx, line, now_ms));
  int32_t slot;
  int take, ok;

  // While a take is crossing every line is one of its rows, so nothing else is read until END
  if (ev.cmd == LINK_CMD_NONE && g_take_rx.state != TAKE_RX_ROWS)
  {
    if (strcmp(line, "OPEN") == 0)
    {
      ev.cmd = LINK_CMD_OPEN;
    }
    else if (strcmp(line, "REBUILD DONE") == 0)
    {
      ev.cmd = LINK_CMD_REBUILD_DONE;
    }
    else if (strcmp(line, "REBUILD FAIL") == 0)
    {
      ev.cmd = LINK_CMD_REBUILD_FAIL;
    }
    else if (strcmp(line, "ENROL STOP") == 0)
    {
      ev.cmd = LINK_CMD_ENROL_STOP;
    }
    else if (parse_slot_line(line, "FORGET", &slot))
    {
      ev = (link_event_t){LINK_CMD_FORGET, slot, 0, 0, 0};
    }
    else if (parse_slot_line(line, "ENROL", &slot))
    {
      ev = (link_event_t){LINK_CMD_ENROL, slot, 0, 0, 0};
    }
    else if (take_parse_answer(line, &slot, &take, &ok))
    {
      ev = (link_event_t){LINK_CMD_TAKE_ANSWER, slot, take, ok, 0};
    }
  }

  g_rx_len = 0;
  g_rx_overflow = 0;
  return ev;
}

link_event_t link_feed_byte(uint8_t byte, uint32_t now_ms)
{
  const link_event_t none = {LINK_CMD_NONE, 0, 0, 0, 0};
  if (byte == '\n')
  {
    return parse_completed_line(now_ms);
  }
  if (byte == '\r')
  {
    return none;
  }

  if (g_rx_len + 1 < sizeof(g_rx_buf))
  {
    g_rx_buf[g_rx_len++] = (char)byte;
  }
  else
  {
    g_rx_overflow = 1;
  }
  return none;
}

link_event_t link_feed_bytes(const uint8_t *data, size_t len, uint32_t now_ms)
{
  link_event_t result = {LINK_CMD_NONE, 0, 0, 0, 0};
  if (data == NULL)
  {
    return result;
  }
  for (size_t i = 0; i < len; i++)
  {
    link_event_t ev = link_feed_byte(data[i], now_ms);
    if (ev.cmd != LINK_CMD_NONE)
    {
      result = ev;
    }
  }
  return result;
}

link_event_t link_poll(uint32_t now_ms)
{
  return take_event(take_rx_poll(&g_take_rx, now_ms));
}
