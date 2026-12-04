/* bulk_transfer.h on a PC, verifying Interface 4 bulk framing, zlib CRC-32,
 * wand/retired direct payload parsing, downward command holding, and streaming
 * rebuild JSON decoding. From firmware/esp32:
 *
 *   gcc -Wall -Wextra -Iesp32_bridge test/test_bulk_transfer.c -o test_bulk_transfer.exe
 *   ./test_bulk_transfer.exe
 */
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

#include "bulk_transfer.h"

static uint32_t crc32_of(const char *s)
{
  uint32_t c = bulk_crc32_init();
  c = bulk_crc32_update(c, s, strlen(s));
  return bulk_crc32_final(c);
}

static void test_crc32_matches_zlib_vectors(void)
{
  assert(crc32_of("") == 0x00000000U);
  assert(crc32_of("123456789") == 0xCBF43926U);
  /* Incremental update equals one-shot */
  uint32_t inc = bulk_crc32_init();
  inc = bulk_crc32_update(inc, "1,-1,16384,0,0,0,0\n", 19);
  inc = bulk_crc32_update(inc, "2,-32768,32767,1,-1,7,1\n", 24);
  assert(bulk_crc32_final(inc) == crc32_of("1,-1,16384,0,0,0,0\n2,-32768,32767,1,-1,7,1\n"));
}

static void test_csv_row_validation(void)
{
  assert(bulk_validate_csv_row("0,0,0,0,0,0,0") == 1);
  assert(bulk_validate_csv_row("-32768,32767,-1,0,100,-200,1") == 1);

  /* Bad column counts */
  assert(bulk_validate_csv_row("0,0,0,0,0,0") == 0);
  assert(bulk_validate_csv_row("0,0,0,0,0,0,1,0") == 0);
  assert(bulk_validate_csv_row("") == 0);

  /* Out of int16 range or invalid btn */
  assert(bulk_validate_csv_row("32768,0,0,0,0,0,1") == 0);
  assert(bulk_validate_csv_row("-32769,0,0,0,0,0,1") == 0);
  assert(bulk_validate_csv_row("0,0,0,0,0,0,2") == 0);
  assert(bulk_validate_csv_row("0,0,0,0,0,0,-1") == 0);

  /* Non-digits / whitespace */
  assert(bulk_validate_csv_row("0, 0,0,0,0,0,1") == 0);
  assert(bulk_validate_csv_row("abc,0,0,0,0,0,1") == 0);
  assert(bulk_validate_csv_row("0,,0,0,0,0,1") == 0);
}

static void test_header_end_and_ack_parsers(void)
{
  int32_t slot = -1;
  int take = -1;
  int rows = -1;

  assert(bulk_parse_rec_header("REC 4 2 120", &slot, &take, &rows) == 1);
  assert(slot == 4 && take == 2 && rows == 120);

  /* Too many rows -> refused with -1 while still exposing slot and take for REC FAIL */
  assert(bulk_parse_rec_header("REC 7 3 999", &slot, &take, &rows) == -1);
  assert(slot == 7 && take == 3);
  assert(bulk_parse_rec_header("REC 7 6 35", &slot, &take, &rows) == -1);
  assert(bulk_parse_rec_header("REC 7 0 35", &slot, &take, &rows) == -1);
  assert(bulk_parse_rec_header("REC 7 1 0", &slot, &take, &rows) == -1);
  assert(bulk_parse_rec_header("MATCH 7", &slot, &take, &rows) == 0);

  /* END requires exactly 8 lowercase hex digits */
  uint32_t crc = 0;
  assert(bulk_parse_end_line("END cbf43926", &crc) == 1);
  assert(crc == 0xCBF43926U);
  assert(bulk_parse_end_line("END CBF43926", &crc) == 0);
  assert(bulk_parse_end_line("END cbf4392", &crc) == 0);
  assert(bulk_parse_end_line("END cbf439260", &crc) == 0);

  /* REC OK / REC FAIL */
  int is_ok = -1;
  assert(bulk_parse_rec_ack("REC OK 5 3", &slot, &take, &is_ok) == 1);
  assert(slot == 5 && take == 3 && is_ok == 1);
  assert(bulk_parse_rec_ack("REC FAIL 5 3", &slot, &take, &is_ok) == 1);
  assert(slot == 5 && take == 3 && is_ok == 0);
  assert(bulk_parse_rec_ack("REC OK 5 9", &slot, &take, &is_ok) == 0);
}

static void test_bulk_receiver_happy_path_prepends_csv_header(void)
{
  static char buf[BULK_TAKE_BUF_SIZE];
  BulkReceiver rx;
  bulk_rx_init(&rx, buf, sizeof(buf));

  const char *r1 = "1,-1,16384,0,0,0,0";
  const char *r2 = "2,-32768,32767,1,-1,7,1";
  const char *rows_joined = "1,-1,16384,0,0,0,0\n2,-32768,32767,1,-1,7,1\n";
  char end_line[24];
  snprintf(end_line, sizeof(end_line), "END %08lx", (unsigned long)crc32_of(rows_joined));

  assert(bulk_rx_feed_line(&rx, "MATCH 1", 100) == BULK_RX_NOT_BULK);
  assert(bulk_rx_feed_line(&rx, "REC 3 2 2", 100) == BULK_RX_IN_PROGRESS);
  assert(bulk_rx_is_active(&rx) == 1);
  assert(bulk_rx_feed_line(&rx, r1, 110) == BULK_RX_IN_PROGRESS);
  assert(bulk_rx_feed_line(&rx, r2, 120) == BULK_RX_IN_PROGRESS);
  assert(bulk_rx_feed_line(&rx, end_line, 130) == BULK_RX_COMPLETE);
  assert(bulk_rx_is_active(&rx) == 0);
  assert(rx.result_slot == 3 && rx.result_take == 2);

  const char *expected_body =
      "ax,ay,az,gx,gy,gz,btn\n"
      "1,-1,16384,0,0,0,0\n"
      "2,-32768,32767,1,-1,7,1\n";
  assert(rx.buf_len == strlen(expected_body));
  assert(strcmp(buf, expected_body) == 0);
}

static void test_bulk_receiver_rejects_errors_and_timeouts(void)
{
  static char buf[BULK_TAKE_BUF_SIZE];
  BulkReceiver rx;
  bulk_rx_init(&rx, buf, sizeof(buf));

  /* 1. Oversized header refused immediately before any row arrives */
  assert(bulk_rx_feed_line(&rx, "REC 2 1 606", 100) == BULK_RX_FAIL);
  assert(rx.result_slot == 2 && rx.result_take == 1);
  assert(bulk_rx_is_active(&rx) == 0);

  /* 2. CRC mismatch */
  assert(bulk_rx_feed_line(&rx, "REC 2 1 1", 200) == BULK_RX_IN_PROGRESS);
  assert(bulk_rx_feed_line(&rx, "0,0,0,0,0,0,1", 210) == BULK_RX_IN_PROGRESS);
  assert(bulk_rx_feed_line(&rx, "END 00000000", 220) == BULK_RX_FAIL);
  assert(rx.result_slot == 2 && rx.result_take == 1);

  /* 3. Wrong row count (fewer rows than declared) */
  uint32_t c = crc32_of("0,0,0,0,0,0,1\n");
  char end_line[24];
  snprintf(end_line, sizeof(end_line), "END %08lx", (unsigned long)c);
  assert(bulk_rx_feed_line(&rx, "REC 2 1 2", 300) == BULK_RX_IN_PROGRESS);
  assert(bulk_rx_feed_line(&rx, "0,0,0,0,0,0,1", 310) == BULK_RX_IN_PROGRESS);
  assert(bulk_rx_feed_line(&rx, end_line, 320) == BULK_RX_FAIL);

  /* 4. Bad row or overflow mid-take fails at END */
  assert(bulk_rx_feed_line(&rx, "REC 2 1 1", 400) == BULK_RX_IN_PROGRESS);
  assert(bulk_rx_feed_line(&rx, "0,0,0,0,0,0,9", 410) == BULK_RX_IN_PROGRESS);
  assert(bulk_rx_feed_line(&rx, end_line, 420) == BULK_RX_FAIL);

  assert(bulk_rx_feed_line(&rx, "REC 2 1 1", 450) == BULK_RX_IN_PROGRESS);
  assert(bulk_rx_feed_line(&rx, "0,0,0,0,0,0,1", 460) == BULK_RX_IN_PROGRESS);
  bulk_rx_mark_invalid(&rx, 465);
  assert(bulk_rx_feed_line(&rx, end_line, 470) == BULK_RX_FAIL);

  /* 5. New REC before END fails interrupted take */
  assert(bulk_rx_feed_line(&rx, "REC 4 2 2", 500) == BULK_RX_IN_PROGRESS);
  assert(bulk_rx_feed_line(&rx, "0,0,0,0,0,0,1", 510) == BULK_RX_IN_PROGRESS);
  assert(bulk_rx_feed_line(&rx, "REC 4 3 2", 520) == BULK_RX_FAIL);
  assert(rx.result_slot == 4 && rx.result_take == 2);
  assert(bulk_rx_is_active(&rx) == 0);

  /* 6. 3-second inter-line timeout survives millis() rollover */
  uint32_t before_wrap = 0xFFFFFFFFU - 1000U;
  assert(bulk_rx_feed_line(&rx, "REC 9 5 2", before_wrap) == BULK_RX_IN_PROGRESS);
  assert(bulk_rx_check_timeout(&rx, before_wrap + BULK_RX_TIMEOUT_MS) == 0);
  assert(bulk_rx_check_timeout(&rx, before_wrap + BULK_RX_TIMEOUT_MS + 1U) == 1);
  assert(rx.result_slot == 9 && rx.result_take == 5);
  assert(bulk_rx_is_active(&rx) == 0);
}

static void test_prepare_tx_take_inplace_and_roundtrip(void)
{
  static char buf[BULK_TAKE_BUF_SIZE];
  const char *backend_csv =
      "ax,ay,az,gx,gy,gz,btn\r\n"
      "10,-10,16384,0,0,0,0\r\n"
      "11,-32768,32767,5,-5,7,1\r\n";
  strcpy(buf, backend_csv);

  size_t tx_len = 0;
  int rows = 0;
  uint32_t crc = 0;
  /* In-place strip & normalize into the same buffer */
  assert(bulk_prepare_tx_take(buf, strlen(buf), buf, sizeof(buf), &tx_len, &rows, &crc) == 0);
  assert(rows == 2);
  const char *expected_rows = "10,-10,16384,0,0,0,0\n11,-32768,32767,5,-5,7,1\n";
  assert(tx_len == strlen(expected_rows));
  assert(strcmp(buf, expected_rows) == 0);
  assert(crc == crc32_of(expected_rows));

  /* Missing header is rejected */
  const char *no_hdr = "10,-10,16384,0,0,0,0\n";
  assert(bulk_prepare_tx_take(no_hdr, strlen(no_hdr), buf, sizeof(buf), &tx_len, &rows, &crc) == -1);
}

typedef struct
{
  int32_t slots[64];
  int count;
} CollectedSlots;

static void collect_slot_cb(int32_t slot, void *ctx)
{
  CollectedSlots *c = (CollectedSlots *)ctx;
  assert(c->count < 64);
  c->slots[c->count++] = slot;
}

static void test_retired_slots_direct_payload_over_64_bytes(void)
{
  /* 25 three-digit slots = 100 bytes, well past the old 64-byte onMqttMessage buffer */
  char payload[256];
  size_t pos = 0;
  for (int i = 0; i < 25; i++)
  {
    int n = snprintf(payload + pos, sizeof(payload) - pos, "%s%d", i == 0 ? "" : " ", 100 + i);
    pos += (size_t)n;
  }
  assert(pos > 64);

  CollectedSlots out;
  out.count = 0;
  int emitted = bulk_parse_retired_slots((const uint8_t *)payload, pos, collect_slot_cb, &out);
  assert(emitted == 25 && out.count == 25);
  assert(out.slots[0] == 100);
  assert(out.slots[24] == 124);

  /* Extra whitespace and malformed tokens */
  out.count = 0;
  const char *messy = "  4   9\tbad -2 12\n";
  emitted = bulk_parse_retired_slots((const uint8_t *)messy, strlen(messy), collect_slot_cb, &out);
  assert(emitted == 3 && out.count == 3);
  assert(out.slots[0] == 4 && out.slots[1] == 9 && out.slots[2] == 12);
}

static void test_pending_downward_cmds_fifo(void)
{
  PendingDownwardCmds q;
  pending_cmds_init(&q);
  assert(pending_cmds_peek(&q) == NULL);

  assert(pending_cmds_push(&q, "OPEN") == 1);
  assert(pending_cmds_push(&q, "FORGET 4") == 1);
  assert(pending_cmds_push(&q, "FORGET 9") == 1);

  assert(strcmp(pending_cmds_peek(&q), "OPEN") == 0);
  pending_cmds_pop(&q);
  assert(strcmp(pending_cmds_peek(&q), "FORGET 4") == 0);
  pending_cmds_pop(&q);
  assert(strcmp(pending_cmds_peek(&q), "FORGET 9") == 0);
  pending_cmds_pop(&q);
  assert(pending_cmds_peek(&q) == NULL);
}

typedef struct
{
  int32_t slots[16];
  int takes[16];
  int rows[16];
  int count;
  int fail_on_index;
} StreamCapture;

static int on_stream_take(int32_t slot, int take_1based, char *csv_buf, size_t csv_len, void *raw_ctx)
{
  StreamCapture *cap = (StreamCapture *)raw_ctx;
  if (cap->fail_on_index == cap->count)
  {
    return -1;
  }
  size_t tx_len = 0;
  int rows = 0;
  uint32_t crc = 0;
  /* Prepare in-place exactly as esp32_bridge.ino does */
  assert(bulk_prepare_tx_take(csv_buf, csv_len, csv_buf, BULK_TAKE_BUF_SIZE, &tx_len, &rows, &crc) == 0);
  cap->slots[cap->count] = slot;
  cap->takes[cap->count] = take_1based;
  cap->rows[cap->count] = rows;
  cap->count++;
  return 0;
}

static void test_enrolment_json_stream_parses_multiple_slots_and_detects_truncation(void)
{
  static char take_buf[BULK_TAKE_BUF_SIZE];
  StreamCapture cap;
  memset(&cap, 0, sizeof(cap));
  cap.fail_on_index = -1;

  EnrolmentJsonStream s;
  ejs_init(&s, take_buf, sizeof(take_buf), on_stream_take, &cap);

  /* Empty list: valid rebuild with 0 users */
  const char *empty_json = "[]";
  for (size_t i = 0; empty_json[i] != '\0'; i++)
  {
    assert(ejs_feed_byte(&s, empty_json[i]) == 0);
  }
  assert(ejs_is_done(&s) == 1 && cap.count == 0);

  /* Multiple slots & takes with \r\n and \n escapes */
  const char *json =
      "["
      "{\"slot\":2,\"recordings\":["
      "\"ax,ay,az,gx,gy,gz,btn\\r\\n1,2,3,4,5,6,0\\r\\n7,8,9,10,11,12,1\\r\\n\","
      "\"ax,ay,az,gx,gy,gz,btn\\n-1,-2,-3,0,0,0,1\\n\""
      "]},"
      "{\"slot\":15,\"recordings\":["
      "\"ax,ay,az,gx,gy,gz,btn\\n100,200,300,1,2,3,1\\n\""
      "]}"
      "]";

  memset(&cap, 0, sizeof(cap));
  cap.fail_on_index = -1;
  ejs_init(&s, take_buf, sizeof(take_buf), on_stream_take, &cap);
  for (size_t i = 0; json[i] != '\0'; i++)
  {
    assert(ejs_feed_byte(&s, json[i]) == 0);
  }
  assert(ejs_is_done(&s) == 1);
  assert(cap.count == 3);
  assert(cap.slots[0] == 2 && cap.takes[0] == 1 && cap.rows[0] == 2);
  assert(cap.slots[1] == 2 && cap.takes[1] == 2 && cap.rows[1] == 1);
  assert(cap.slots[2] == 15 && cap.takes[2] == 1 && cap.rows[2] == 1);

  /* Truncated JSON is never marked done */
  ejs_init(&s, take_buf, sizeof(take_buf), on_stream_take, &cap);
  const char *truncated = "[{\"slot\":2,\"recordings\":[\"ax,ay,az,gx,gy,gz,btn\\n1,2,3,4,5,6,1\\n\"";
  for (size_t i = 0; truncated[i] != '\0'; i++)
  {
    assert(ejs_feed_byte(&s, truncated[i]) == 0);
  }
  assert(ejs_is_done(&s) == 0);

  /* Callback failure aborts immediately */
  memset(&cap, 0, sizeof(cap));
  cap.fail_on_index = 1;
  ejs_init(&s, take_buf, sizeof(take_buf), on_stream_take, &cap);
  int failed = 0;
  for (size_t i = 0; json[i] != '\0'; i++)
  {
    if (ejs_feed_byte(&s, json[i]) != 0)
    {
      failed = 1;
      break;
    }
  }
  assert(failed == 1);
  assert(cap.count == 1);
}

int main(void)
{
  test_crc32_matches_zlib_vectors();
  test_csv_row_validation();
  test_header_end_and_ack_parsers();
  test_bulk_receiver_happy_path_prepends_csv_header();
  test_bulk_receiver_rejects_errors_and_timeouts();
  test_prepare_tx_take_inplace_and_roundtrip();
  test_retired_slots_direct_payload_over_64_bytes();
  test_pending_downward_cmds_fifo();
  test_enrolment_json_stream_parses_multiple_slots_and_detects_truncation();
  printf("test_bulk_transfer: all assertions passed\n");
  return 0;
}
