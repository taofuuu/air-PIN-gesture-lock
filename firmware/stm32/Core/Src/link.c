#include "link.h"

#include <stdio.h>
#include <string.h>

#define LINK_RX_BUF_SIZE 64
#define LINK_TX_BUF_SIZE 32

static link_tx_fn g_tx_fn = NULL;
static char g_rx_buf[LINK_RX_BUF_SIZE];
static size_t g_rx_len = 0;
static int g_rx_overflow = 0;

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

static link_cmd_t parse_completed_line(void)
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

  link_cmd_t cmd = LINK_CMD_NONE;
  if (!g_rx_overflow && strcmp(g_rx_buf, "OPEN") == 0)
  {
    cmd = LINK_CMD_OPEN;
  }

  g_rx_len = 0;
  g_rx_overflow = 0;
  return cmd;
}

link_cmd_t link_feed_byte(uint8_t byte)
{
  if (byte == '\n')
  {
    return parse_completed_line();
  }
  if (byte == '\r')
  {
    return LINK_CMD_NONE;
  }

  if (g_rx_len + 1 < sizeof(g_rx_buf))
  {
    g_rx_buf[g_rx_len++] = (char)byte;
  }
  else
  {
    g_rx_overflow = 1;
  }
  return LINK_CMD_NONE;
}

link_cmd_t link_feed_bytes(const uint8_t *data, size_t len)
{
  link_cmd_t result = LINK_CMD_NONE;
  if (data == NULL)
  {
    return LINK_CMD_NONE;
  }
  for (size_t i = 0; i < len; i++)
  {
    link_cmd_t cmd = link_feed_byte(data[i]);
    if (cmd != LINK_CMD_NONE)
    {
      result = cmd;
    }
  }
  return result;
}
