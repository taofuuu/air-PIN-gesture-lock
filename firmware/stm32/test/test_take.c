/* take.c on a PC: one enrolment take on the wire, both ways (STRUCTURE.md interface 4). From firmware/stm32:
 *
 *   gcc -Wall -Wextra -Itest/stub -ICore/Inc -ICore/AI Core/Src/take.c test/test_take.c -o test_take.exe
 *   ./test_take.exe
 */
#include <assert.h>
#include <stdio.h>
#include <string.h>

#include "take.h"

static imu_sample_t buf[SECRET_MAX_SAMPLES];
static take_rx_t rx;
static uint32_t now;

static take_rx_result_t feed(const char *line)
{
  return take_rx_line(&rx, line, now);
}

/* A take as the ESP32 sends it: lead lead-in rows, then n gesture rows. Returns END's line. */
static const char *send_rows(int lead, int n, uint32_t *crc_out)
{
  static char end[16];
  uint32_t crc = 0;
  char row[TAKE_ROW_MAX + 1];
  for (int i = 0; i < lead + n; i++)
  {
    imu_sample_t s = {(int16_t)i, -1, 8192, (int16_t)-i, 32767, -32768};
    take_format_row(row, &s, i >= lead);
    assert(feed(row) == TAKE_RX_TAKEN);
    strcat(row, "\n");
    crc = take_crc32(crc, row, strlen(row));
  }
  if (crc_out)
    *crc_out = crc;
  snprintf(end, sizeof end, "END %08lx", (unsigned long)crc);
  return end;
}

static void test_crc_is_zlibs(void)
{
  assert(take_crc32(0, "123456789", 9) == 0xcbf43926u);  // the standard check value
  assert(take_crc32(0, "", 0) == 0);
  // Fed in pieces, as row after row is
  assert(take_crc32(take_crc32(0, "1234", 4), "56789", 5) == 0xcbf43926u);
}

static void test_rows_round_trip_and_odd_rows_are_refused(void)
{
  char row[TAKE_ROW_MAX];
  imu_sample_t s = {-32768, 32767, 0, -1, 1, 12345}, back;
  int btn;
  assert(take_format_row(row, &s, 1) == strlen("-32768,32767,0,-1,1,12345,1"));
  assert(strcmp(row, "-32768,32767,0,-1,1,12345,1") == 0);
  assert(take_parse_row(row, &back, &btn) == 0 && btn == 1 && memcmp(&back, &s, sizeof s) == 0);

  const char *bad[] = {"1,2,3,4,5,6", "1,2,3,4,5,6,7,8", "1,2,3,4,5,6,2", "32768,0,0,0,0,0,1", "-32769,0,0,0,0,0,0",
                       "1,2,3,4,5,6,", "01,2,3,4,5,6,1", "-0,2,3,4,5,6,1", "1, 2,3,4,5,6,1", "a,2,3,4,5,6,1", ""};
  for (size_t i = 0; i < sizeof bad / sizeof *bad; i++)
    assert(take_parse_row(bad[i], &back, &btn) == -1);
}

static void test_headers_and_answers(void)
{
  int32_t slot;
  int take, ok;
  long rows;
  assert(take_parse_header("REC 12 3 205", &slot, &take, &rows) && slot == 12 && take == 3 && rows == 205);
  assert(take_parse_header("REC 2147483647 5 605", &slot, &take, &rows) && slot == 2147483647);
  assert(!take_parse_header("REC 12 0 205", &slot, &take, &rows));  // takes count from 1
  assert(!take_parse_header("REC 12 6 205", &slot, &take, &rows));
  assert(!take_parse_header("REC -1 1 205", &slot, &take, &rows));
  assert(!take_parse_header("REC 2147483648 1 205", &slot, &take, &rows));
  assert(!take_parse_header("REC OK 12 3", &slot, &take, &rows));  // an answer, not a header
  assert(!take_parse_header("REC 12 3", &slot, &take, &rows));

  assert(take_parse_answer("REC OK 12 3", &slot, &take, &ok) && ok && slot == 12 && take == 3);
  assert(take_parse_answer("REC FAIL 0 5", &slot, &take, &ok) && !ok && slot == 0 && take == 5);
  assert(!take_parse_answer("REC OK 12", &slot, &take, &ok));
  assert(!take_parse_answer("REC 12 3 205", &slot, &take, &ok));
}

static void test_a_whole_take_is_received(void)
{
  take_rx_init(&rx, buf, SECRET_MAX_SAMPLES);
  assert(feed("OPEN") == TAKE_RX_NOT_MINE);  // nothing crossing: other lines are someone else's
  assert(feed("REC 7 2 8") == TAKE_RX_TAKEN);
  assert(feed(send_rows(5, 3, NULL)) == TAKE_RX_RECEIVED);
  assert(rx.slot == 7 && rx.take == 2 && rx.n == 3);
  assert(buf[0].ax == 5 && buf[2].ax == 7 && buf[2].gx == -7);  // only the gesture rows are kept
  assert(feed("OPEN") == TAKE_RX_NOT_MINE);  // an OPEN while the take is used is still read

  // Held until released: a resend arriving meanwhile is refused, never written over it
  assert(feed("REC 7 2 8") == TAKE_RX_REFUSED && rx.refused_slot == 7 && rx.refused_take == 2);
  assert(feed("0,0,0,0,0,0,0") == TAKE_RX_NOT_MINE && buf[0].ax == 5);
  take_rx_release(&rx);
  assert(feed("REC 8 1 1") == TAKE_RX_TAKEN);
  assert(feed(send_rows(0, 1, NULL)) == TAKE_RX_RECEIVED && rx.slot == 8 && rx.n == 1);
}

static void test_a_bad_take_is_refused_and_its_rest_dropped(void)
{
  uint32_t crc;
  take_rx_init(&rx, buf, SECRET_MAX_SAMPLES);

  // A wrong CRC
  feed("REC 1 1 3");
  send_rows(1, 2, &crc);
  char wrong[16];
  snprintf(wrong, sizeof wrong, "END %08lx", (unsigned long)(crc ^ 1));
  assert(feed(wrong) == TAKE_RX_REFUSED && rx.refused_slot == 1 && rx.refused_take == 1);

  // Too few rows before END, and too many
  feed("REC 1 2 4");
  assert(feed(send_rows(1, 2, NULL)) == TAKE_RX_REFUSED && rx.refused_take == 2);
  feed("REC 1 3 2");
  feed("0,0,0,0,0,0,0");
  feed("0,0,0,0,0,0,1");
  assert(feed("0,0,0,0,0,0,1") == TAKE_RX_REFUSED && rx.refused_take == 3);
  assert(feed("END 00000000") == TAKE_RX_NOT_MINE);  // the refused take's leftovers are nobody's

  // A bad row, a lead-in row after the gesture began, and too long a lead-in
  feed("REC 1 4 3");
  assert(feed("0,0,0,0,0,0,2") == TAKE_RX_REFUSED);
  feed("REC 1 4 3");
  feed("0,0,0,0,0,0,1");
  assert(feed("0,0,0,0,0,0,0") == TAKE_RX_REFUSED);
  feed("REC 1 4 8");
  for (int i = 0; i < TAKE_LEAD_IN; i++)
    assert(feed("0,0,0,0,0,0,0") == TAKE_RX_TAKEN);
  assert(feed("0,0,0,0,0,0,0") == TAKE_RX_REFUSED);

  // An END that isn't 8 lowercase hex digits is a bad row
  feed("REC 1 5 1");
  feed("0,0,0,0,0,0,1");
  assert(feed("END 0000ABCD") == TAKE_RX_REFUSED);
}

static void test_too_long_a_take_is_refused_before_any_row(void)
{
  take_rx_init(&rx, buf, SECRET_MAX_SAMPLES);
  assert(feed("REC 3 1 606") == TAKE_RX_REFUSED && rx.refused_slot == 3 && rx.refused_take == 1);
  assert(feed("0,0,0,0,0,0,1") == TAKE_RX_NOT_MINE);
  assert(feed("REC 3 1 0") == TAKE_RX_REFUSED);

  // The longest take fits exactly
  feed("REC 3 1 605");
  assert(feed(send_rows(TAKE_LEAD_IN, SECRET_MAX_SAMPLES, NULL)) == TAKE_RX_RECEIVED && rx.n == SECRET_MAX_SAMPLES);

  // A smaller buffer refuses the gesture row that would not fit
  take_rx_init(&rx, buf, 2);
  feed("REC 3 2 3");
  feed("0,0,0,0,0,0,1");
  feed("0,0,0,0,0,0,1");
  assert(feed("0,0,0,0,0,0,1") == TAKE_RX_REFUSED);
}

static void test_no_buffer_refuses_every_take(void)
{
  take_rx_init(&rx, NULL, 0);
  assert(feed("REC 3 1 2") == TAKE_RX_REFUSED && rx.refused_slot == 3);
  assert(feed("0,0,0,0,0,0,1") == TAKE_RX_NOT_MINE);
}

static void test_a_new_header_before_end_refuses_the_old_take(void)
{
  take_rx_init(&rx, buf, SECRET_MAX_SAMPLES);
  feed("REC 4 1 3");
  feed("0,0,0,0,0,0,1");
  assert(feed("REC 4 2 1") == TAKE_RX_REFUSED && rx.refused_slot == 4 && rx.refused_take == 1);
  assert(feed(send_rows(0, 1, NULL)) == TAKE_RX_RECEIVED && rx.take == 2);

  // A new header that is itself refused still reports the old take, which is the one cut short
  take_rx_release(&rx);
  feed("REC 4 3 3");
  assert(feed("REC 4 4 9999") == TAKE_RX_REFUSED && rx.refused_take == 3);
}

static void test_a_silent_take_times_out(void)
{
  take_rx_init(&rx, buf, SECRET_MAX_SAMPLES);
  now = 0xfffff000u;  // across the 32-bit tick wrap
  feed("REC 5 1 3");
  now += TAKE_RX_TIMEOUT_MS;
  assert(take_rx_poll(&rx, now) == TAKE_RX_TAKEN);
  feed("0,0,0,0,0,0,1");  // each line restarts the wait
  now += TAKE_RX_TIMEOUT_MS;
  assert(take_rx_poll(&rx, now) == TAKE_RX_TAKEN);
  now += 1;
  assert(take_rx_poll(&rx, now) == TAKE_RX_REFUSED && rx.refused_slot == 5 && rx.refused_take == 1);
  assert(take_rx_poll(&rx, now + 99999) == TAKE_RX_TAKEN);  // refused once
  now = 0;
}

static void test_a_sender_resends_twice_then_fails(void)
{
  take_tx_t tx;
  take_tx_start(&tx, 9, 1);
  assert(take_tx_poll(&tx, 0) == TAKE_TX_SEND);
  take_tx_sent(&tx, 0);
  assert(take_tx_poll(&tx, TAKE_ANSWER_TIMEOUT_MS - 1) == TAKE_TX_WAITING);
  assert(take_tx_poll(&tx, TAKE_ANSWER_TIMEOUT_MS) == TAKE_TX_SEND);  // no answer: resend 1
  take_tx_sent(&tx, 20000);
  take_tx_answer(&tx, 9, 2, 0);                                        // another take's answer
  assert(take_tx_poll(&tx, 20001) == TAKE_TX_WAITING);
  take_tx_answer(&tx, 9, 1, 0);                                        // REC FAIL: resend 2
  assert(take_tx_poll(&tx, 20002) == TAKE_TX_SEND);
  take_tx_sent(&tx, 20002);
  take_tx_answer(&tx, 9, 1, 0);
  assert(take_tx_poll(&tx, 20003) == TAKE_TX_FAILED);
  take_tx_answer(&tx, 9, 1, 1);                                        // too late to count
  assert(take_tx_poll(&tx, 20004) == TAKE_TX_FAILED);
}

static void test_a_sender_stops_at_rec_ok(void)
{
  take_tx_t tx;
  take_tx_start(&tx, 9, 3);
  take_tx_sent(&tx, 0);
  take_tx_answer(&tx, 9, 3, 1);
  assert(take_tx_poll(&tx, 99999) == TAKE_TX_STORED);

  // A REC OK that arrives just after its wait ran out still means the take is stored
  take_tx_start(&tx, 9, 4);
  take_tx_sent(&tx, 0);
  assert(take_tx_poll(&tx, TAKE_ANSWER_TIMEOUT_MS) == TAKE_TX_SEND);
  take_tx_answer(&tx, 9, 4, 1);
  assert(take_tx_poll(&tx, TAKE_ANSWER_TIMEOUT_MS + 1) == TAKE_TX_STORED);
}

int main(void)
{
  test_crc_is_zlibs();
  test_rows_round_trip_and_odd_rows_are_refused();
  test_headers_and_answers();
  test_a_whole_take_is_received();
  test_a_bad_take_is_refused_and_its_rest_dropped();
  test_too_long_a_take_is_refused_before_any_row();
  test_no_buffer_refuses_every_take();
  test_a_new_header_before_end_refuses_the_old_take();
  test_a_silent_take_times_out();
  test_a_sender_resends_twice_then_fails();
  test_a_sender_stops_at_rec_ok();
  puts("test_take: all assertions passed");
  return 0;
}
