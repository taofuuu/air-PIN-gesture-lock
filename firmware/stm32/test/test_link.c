/* link.c on a PC, verifying the STM32 <-> ESP32 UART line protocol. From firmware/stm32:
 *
 *   gcc -Wall -Wextra -Itest/stub -ICore/Inc -ICore/AI Core/Src/link.c Core/Src/take.c test/test_link.c -o test_link.exe
 *   ./test_link.exe
 */
#include <assert.h>
#include <stdio.h>
#include <string.h>

#include "link.h"
#include "take.h"

static char tx_capture[32768];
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

static link_event_t feed(const char *text)
{
  return link_feed_bytes((const uint8_t *)text, strlen(text), 0);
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

  reset_tx();
  link_send_rebuild();
  assert(strcmp(tx_capture, "REBUILD\n") == 0);

  reset_tx();
  link_send_rec_answer(2147483647, 5, 1);
  link_send_rec_answer(0, 1, 0);
  assert(strcmp(tx_capture, "REC OK 2147483647 5\nREC FAIL 0 1\n") == 0);

  /* An enrolment hold's outcome, for the dashboard: the longest line must fit LINK_TX_BUF_SIZE */
  reset_tx();
  link_send_try(7, LINK_TRY_TAKEN, 2);
  link_send_try(7, LINK_TRY_AGAIN, 3);
  link_send_try(7, LINK_TRY_REDO, 4);
  link_send_try(7, LINK_TRY_COMMON, 1);
  link_send_try(2147483647, LINK_TRY_AGREED, 5);
  link_send_try(7, LINK_TRY_FAILED, 5);
  assert(strcmp(tx_capture, "TRY 7 TAKEN 2\nTRY 7 AGAIN 3\nTRY 7 REDO 4\nTRY 7 COMMON 1\nTRY 2147483647 AGREED 5\n"
                            "TRY 7 FAILED 5\n") == 0);
}

static void test_incoming_open_command(void)
{
  link_init(fake_tx);

  assert(feed("OPEN\n").cmd == LINK_CMD_OPEN);
  assert(feed("OPEN\r\n").cmd == LINK_CMD_OPEN);
  assert(feed("PING\nOPEN_NOW\nopen\n").cmd == LINK_CMD_NONE);
}

static void test_incoming_forget_and_rebuild_lines(void)
{
  link_init(fake_tx);

  link_event_t ev = feed("FORGET 12\n");
  assert(ev.cmd == LINK_CMD_FORGET && ev.slot == 12);
  ev = feed("FORGET 2147483647\r\n");
  assert(ev.cmd == LINK_CMD_FORGET && ev.slot == 2147483647);
  assert(feed("FORGET\nFORGET -1\nFORGET 2147483648\nFORGET 012\nFORGET 1 2\nFORGET x\n").cmd == LINK_CMD_NONE);

  assert(feed("REBUILD DONE\n").cmd == LINK_CMD_REBUILD_DONE);
  assert(feed("REBUILD FAIL\n").cmd == LINK_CMD_REBUILD_FAIL);
  assert(feed("REBUILD\n").cmd == LINK_CMD_NONE);  // the STM32 sends that one, never receives it

  ev = feed("REC OK 7 3\n");
  assert(ev.cmd == LINK_CMD_TAKE_ANSWER && ev.slot == 7 && ev.take == 3 && ev.ok);
  ev = feed("REC FAIL 7 4\n");
  assert(ev.cmd == LINK_CMD_TAKE_ANSWER && ev.slot == 7 && ev.take == 4 && !ev.ok);
}

static void test_incoming_enrol_lines(void)
{
  link_init(fake_tx);

  link_event_t ev = feed("ENROL 12\n");
  assert(ev.cmd == LINK_CMD_ENROL && ev.slot == 12);
  ev = feed("ENROL 2147483647\r\n");
  assert(ev.cmd == LINK_CMD_ENROL && ev.slot == 2147483647);
  assert(feed("ENROL STOP\n").cmd == LINK_CMD_ENROL_STOP);
  assert(feed("ENROL\nENROL -1\nENROL 2147483648\nENROL 012\nENROL 1 2\nENROL STOPPED\nenrol 3\n").cmd ==
         LINK_CMD_NONE);
}

static void test_overflow_recovery(void)
{
  link_init(fake_tx);

  /* Send more bytes than internal line buffer before newline, then a valid OPEN */
  for (int i = 0; i < 100; i++)
  {
    assert(link_feed_byte('A', 0).cmd == LINK_CMD_NONE);
  }
  assert(link_feed_byte('\n', 0).cmd == LINK_CMD_NONE);

  assert(feed("OPEN\n").cmd == LINK_CMD_OPEN);
}

static void test_a_line_that_lost_a_byte_is_junk(void)
{
  link_init(fake_tx);

  const char lost[] = {(char)LINK_LOST_BYTE, '\0'};
  char line[32];
  snprintf(line, sizeof line, "FORGET 1%s\n", lost);  // was FORGET 12
  assert(feed(line).cmd == LINK_CMD_NONE);
  snprintf(line, sizeof line, "OP%sEN\n", lost);
  assert(feed(line).cmd == LINK_CMD_NONE);
  snprintf(line, sizeof line, "%sOPEN\n", lost);  // the newline before it was lost: both lines are junk
  assert(feed(line).cmd == LINK_CMD_NONE);
  assert(feed("OPEN\n").cmd == LINK_CMD_OPEN);
}

/* A take this board sends is read back, CRC and all, by the receiver the other board would run. */
static void test_a_sent_take_is_received_intact(void)
{
  static imu_sample_t lead_in[TAKE_LEAD_IN], gesture[SECRET_MAX_SAMPLES], back[SECRET_MAX_SAMPLES];
  for (int i = 0; i < TAKE_LEAD_IN; i++)
    lead_in[i] = (imu_sample_t){(int16_t)i, 0, 8192, 0, 0, 0};
  for (int i = 0; i < SECRET_MAX_SAMPLES; i++)
    gesture[i] = (imu_sample_t){-32768, 32767, (int16_t)i, (int16_t)-i, -32768, -32768};  // the longest rows

  link_init(fake_tx);
  reset_tx();
  link_send_take(2147483647, 5, lead_in, TAKE_LEAD_IN, gesture, SECRET_MAX_SAMPLES);
  assert(strncmp(tx_capture, "REC 2147483647 5 605\n", 21) == 0);

  link_init(fake_tx);
  link_accept_takes(back, SECRET_MAX_SAMPLES);
  link_event_t ev = link_feed_bytes((const uint8_t *)tx_capture, tx_len, 0);
  assert(ev.cmd == LINK_CMD_TAKE_RECEIVED && ev.slot == 2147483647 && ev.take == 5);
  assert(ev.samples == SECRET_MAX_SAMPLES && memcmp(back, gesture, sizeof gesture) == 0);
}

static void test_receiving_takes(void)
{
  static imu_sample_t buf[SECRET_MAX_SAMPLES];
  const char *take = "REC 3 1 2\n0,0,0,0,0,0,0\n1,2,3,4,5,6,1\n";
  char end[16];
  uint32_t crc = take_crc32(0, "0,0,0,0,0,0,0\n1,2,3,4,5,6,1\n", 28);
  snprintf(end, sizeof end, "END %08lx\r\n", (unsigned long)crc);

  /* Before link_accept_takes() every take is refused at its header, and its rows are ignored */
  link_init(fake_tx);
  link_event_t ev = feed(take);
  assert(ev.cmd == LINK_CMD_TAKE_REFUSED && ev.slot == 3 && ev.take == 1);
  assert(feed(end).cmd == LINK_CMD_NONE);

  link_accept_takes(buf, SECRET_MAX_SAMPLES);
  assert(feed(take).cmd == LINK_CMD_NONE);
  ev = feed(end);
  assert(ev.cmd == LINK_CMD_TAKE_RECEIVED && ev.slot == 3 && ev.take == 1 && ev.samples == 1);
  assert(buf[0].ax == 1 && buf[0].gz == 6);

  /* An OPEN while the take is being used is still read; a resend of it is refused until it is used */
  assert(feed("OPEN\n").cmd == LINK_CMD_OPEN);
  assert(feed(take).cmd == LINK_CMD_TAKE_REFUSED);
  assert(feed(end).cmd == LINK_CMD_NONE);
  link_take_used();
  feed(take);
  assert(feed(end).cmd == LINK_CMD_TAKE_RECEIVED);
  link_take_used();

  /* Mid-take, every line is a row: an OPEN there is a bad row, as is an overlong line */
  feed("REC 3 2 2\n0,0,0,0,0,0,0\n");
  ev = feed("OPEN\n");
  assert(ev.cmd == LINK_CMD_TAKE_REFUSED && ev.slot == 3 && ev.take == 2);
  feed("REC 3 3 2\n0,0,0,0,0,0,0\n");
  ev = feed("0,0,0,0,0,0,1,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0\n");
  assert(ev.cmd == LINK_CMD_TAKE_REFUSED && ev.take == 3);

  /* A take that falls silent is refused by link_poll() */
  link_feed_bytes((const uint8_t *)"REC 3 4 2\n", 10, 1000);
  assert(link_poll(1000 + TAKE_RX_TIMEOUT_MS).cmd == LINK_CMD_NONE);
  ev = link_poll(1001 + TAKE_RX_TIMEOUT_MS);
  assert(ev.cmd == LINK_CMD_TAKE_REFUSED && ev.slot == 3 && ev.take == 4);
}

int main(void)
{
  test_outgoing_messages();
  test_incoming_open_command();
  test_incoming_forget_and_rebuild_lines();
  test_incoming_enrol_lines();
  test_overflow_recovery();
  test_a_line_that_lost_a_byte_is_junk();
  test_a_sent_take_is_received_intact();
  test_receiving_takes();
  printf("test_link: all assertions passed\n");
  return 0;
}
