/* link.c on a PC, verifying the STM32 <-> ESP32 UART line protocol. From firmware/stm32:
 *
 *   gcc -Wall -Wextra -ICore/Inc Core/Src/link.c test/test_link.c -o test_link.exe
 *   ./test_link.exe
 */
#include <assert.h>
#include <stdio.h>
#include <string.h>

#include "link.h"

static char tx_capture[256];
static size_t tx_len = 0;

static void reset_tx(void)
{
  memset(tx_capture, 0, sizeof(tx_capture));
  tx_len = 0;
}

static void fake_tx(const uint8_t *data, size_t len)
{
  assert(tx_len + len < sizeof(tx_capture));
  memcpy(tx_capture + tx_len, data, len);
  tx_len += len;
  tx_capture[tx_len] = '\0';
}

static void test_outgoing_messages(void)
{
  link_init(fake_tx);

  reset_tx();
  link_send_match(0);
  assert(strcmp(tx_capture, "MATCH 0\n") == 0);

  /* ADR 0008: slots only grow, so a high one is still a plain integer */
  reset_tx();
  link_send_match(2147483647);
  assert(strcmp(tx_capture, "MATCH 2147483647\n") == 0);

  reset_tx();
  link_send_no_match();
  assert(strcmp(tx_capture, "NO MATCH\n") == 0);

  reset_tx();
  link_send_unsure();
  assert(strcmp(tx_capture, "UNSURE\n") == 0);

  reset_tx();
  link_send_unlock_ok();
  assert(strcmp(tx_capture, "UNLOCK OK\n") == 0);

  reset_tx();
  link_send_unlock_fail();
  assert(strcmp(tx_capture, "UNLOCK FAIL\n") == 0);
}

static void test_incoming_open_command(void)
{
  link_init(fake_tx);

  const char *lf_msg = "OPEN\n";
  assert(link_feed_bytes((const uint8_t *)lf_msg, strlen(lf_msg)) == LINK_CMD_OPEN);

  const char *crlf_msg = "OPEN\r\n";
  assert(link_feed_bytes((const uint8_t *)crlf_msg, strlen(crlf_msg)) == LINK_CMD_OPEN);

  const char *noise = "PING\nOPEN_NOW\nopen\n";
  assert(link_feed_bytes((const uint8_t *)noise, strlen(noise)) == LINK_CMD_NONE);
}

static void test_overflow_recovery(void)
{
  link_init(fake_tx);

  /* Send more bytes than internal line buffer before newline, then a valid OPEN */
  for (int i = 0; i < 100; i++)
  {
    assert(link_feed_byte('A') == LINK_CMD_NONE);
  }
  assert(link_feed_byte('\n') == LINK_CMD_NONE);

  const char *valid = "OPEN\n";
  assert(link_feed_bytes((const uint8_t *)valid, strlen(valid)) == LINK_CMD_OPEN);
}

int main(void)
{
  test_outgoing_messages();
  test_incoming_open_command();
  test_overflow_recovery();
  printf("test_link: all assertions passed\n");
  return 0;
}
