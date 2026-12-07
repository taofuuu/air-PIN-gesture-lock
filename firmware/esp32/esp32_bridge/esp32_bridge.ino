/*
 * Air PIN Gesture Lock — ESP32-S3 UART <-> MQTT & HTTPS Bridge (Arduino IDE)
 *
 * Protocol (STRUCTURE.md interfaces 4 & 5, 115200 8N1, one line per message):
 *   STM32 -> ESP32 -> MQTT (wand/events):
 *     MATCH <slot>     (secret gesture recognised, ADR 0008)
 *     NO MATCH         (failed attempt)
 *     UNSURE           (unreadable gesture, not an attempt)
 *     UNLOCK OK
 *     UNLOCK FAIL
 *     TRY <slot> <TAKEN|AGAIN|REDO|COMMON|AGREED|FAILED> <1-5>   (how an enrolment went)
 *
 *   MQTT (wand/cmd) -> ESP32 -> STM32:
 *     OPEN             (remote unlock from web dashboard)
 *     ENROL <slot>     (record a new secret gesture for that slot and send its five takes)
 *     ENROL STOP       (the dashboard cancelled the enrolment)
 *
 *   MQTT (wand/retired, retained QoS 1) -> ESP32 -> STM32 (ADR 0012):
 *     FORGET <slot>    (one line per retired slot)
 *
 *   ESP32 -> MQTT (wand/status, retained + LWT):
 *     online / offline
 *
 *   Enrolment upload (STM32 -> ESP32 -> HTTPS PUT /api/device/enrolment-recordings/{slot}/{take}):
 *     STM32 -> ESP32:  REC <slot> <take> <rows> ... <rows CSV lines> ... END <crc32>
 *     ESP32 -> STM32:  REC OK <slot> <take>   (only after backend returns 200)
 *                      REC FAIL <slot> <take> (on bad framing/CRC/timeout or failed upload)
 *
 *   Rebuild download (STM32 -> ESP32 -> HTTPS GET /api/device/enrolment-recordings -> STM32):
 *     STM32 -> ESP32:  REBUILD
 *     ESP32 -> STM32:  REC <slot> <take> <rows> ... END <crc32>   (waits 10 s for REC OK, up to 2 retries)
 *                      REBUILD DONE   (all takes acknowledged; also published on wand/events)
 *                      REBUILD FAIL   (TLS/auth/HTTP error or take failed after retries)
 *
 * Standalone testing without STM32:
 *   Open Arduino IDE Serial Monitor at 115200 baud (Newline) and type:
 *     MATCH 2
 *     UNLOCK OK
 *     UNLOCK FAIL
 *   Lines typed into USB Serial are treated identically to STM32 UART lines.
 */

#include <WiFi.h>
#include <WiFiClientSecure.h>
#include <HTTPClient.h>
#include <PubSubClient.h>

#include "config.h"
#include "bulk_transfer.h"
#include "event_queue.h"

HardwareSerial STM32Serial(1);

#if MQTT_USE_TLS
WiFiClientSecure netClient;
#else
WiFiClient netClient;
#endif

#if BACKEND_USE_TLS
WiFiClientSecure backendClient;
#else
WiFiClient backendClient;
#endif

PubSubClient mqttClient(netClient);

static char stm32LineBuf[64];
static size_t stm32LineLen = 0;
static bool stm32LineOverflow = false;

static char usbLineBuf[64];
static size_t usbLineLen = 0;
static bool usbLineOverflow = false;

static EventQueue eventQueue;

/* Single-take buffer shared between upload and rebuild download (never holds a user's five takes) */
static char takeBuf[BULK_TAKE_BUF_SIZE];
static BulkReceiver bulkRx;

static unsigned long lastWifiRetryMs = 0;
static unsigned long lastMqttRetryMs = 0;
static bool wifiStarted = false;
static bool wifiWasConnected = false;
static const unsigned long WIFI_RETRY_INTERVAL_MS = 15000;
static const unsigned long RETRY_INTERVAL_MS = 3000;
static const uint16_t MQTT_PACKET_BUFFER_SIZE = 4096; /* ADR 0012: holds ~1000 retired slots */
/* Connect + read stays under STM32's 10 s REC ack timeout so a slow backend never triggers a mid-PUT resend */
static const int32_t HTTP_CONNECT_TIMEOUT_MS = 3000;
static const uint32_t HTTP_TIMEOUT_MS = 6000;
static const uint32_t HTTP_STREAM_STALL_MS = 15000;

static bool isDigits(const char *p)
{
  if (*p == '\0')
  {
    return false;
  }
  while (*p != '\0')
  {
    if (*p < '0' || *p > '9')
    {
      return false;
    }
    p++;
  }
  return true;
}

/* "TRY <slot> <TAKEN|AGAIN|REDO|COMMON|AGREED|FAILED> <1-5>": how an enrolment went, for the dashboard */
static bool isTryLine(const char *line)
{
  static const char *const words[] = {"TAKEN", "AGAIN", "REDO", "COMMON", "AGREED", "FAILED"};
  if (strncmp(line, "TRY ", 4) != 0)
  {
    return false;
  }
  const char *p = line + 4;
  const char *slotEnd = p;
  while (*slotEnd >= '0' && *slotEnd <= '9')
  {
    slotEnd++;
  }
  if (slotEnd == p || *slotEnd != ' ')
  {
    return false;
  }
  p = slotEnd + 1;
  for (size_t i = 0; i < sizeof(words) / sizeof(words[0]); i++)
  {
    size_t len = strlen(words[i]);
    if (strncmp(p, words[i], len) == 0 && p[len] == ' ')
    {
      return p[len + 1] >= '1' && p[len + 1] <= '5' && p[len + 2] == '\0';
    }
  }
  return false;
}

static bool isValidProtocolLine(const char *line)
{
  if (strcmp(line, "UNLOCK OK") == 0 || strcmp(line, "UNLOCK FAIL") == 0 ||
      strcmp(line, "NO MATCH") == 0 || strcmp(line, "UNSURE") == 0)
  {
    return true;
  }

  /* Match "MATCH <slot>", a plain non-negative int (ADR 0008) */
  if (strncmp(line, "MATCH ", 6) == 0)
  {
    return isDigits(line + 6);
  }

  return isTryLine(line);
}

/* ---- Downward command delivery (OPEN & FORGET <slot>) ---- */

static void emitDownwardCmdNow(const char *cmd)
{
  STM32Serial.print(cmd);
  STM32Serial.print('\n');
  Serial.printf("[CMD -> STM32] %s\n", cmd);
}

static void onRetiredSlot(int32_t slot, void * /*ctx*/)
{
  char cmd[24];
  snprintf(cmd, sizeof(cmd), "FORGET %ld", (long)slot);
  emitDownwardCmdNow(cmd);
}

/* ---- Event replay queue (wand/events, ADR 0010) ---- */

static void queueForReplay(const char *line, const char *origin)
{
  int lostOldest = event_queue_push(&eventQueue, line, millis());
  if (lostOldest)
  {
    Serial.printf("[%s] Replay queue full, oldest event lost\n", origin);
  }
  Serial.printf("[%s] Queued for replay: %s\n", origin, line);
}

static void publishWandEvent(const char *line, const char *origin)
{
  /* Queue while the broker is away, and keep queueing while a replay is still pending, so the
     backend sees the events in the order the wand produced them (#54, ADR 0010) */
  if (!mqttClient.connected() || event_queue_count(&eventQueue) > 0)
  {
    queueForReplay(line, origin);
    return;
  }

  bool ok = mqttClient.publish(MQTT_TOPIC_EVENTS, line, false);
  Serial.printf("[%s -> MQTT %s] %s (%s)\n", origin, MQTT_TOPIC_EVENTS, line, ok ? "OK" : "FAIL");
  if (!ok)
  {
    queueForReplay(line, origin);
    event_queue_note_failure(&eventQueue, millis());
  }
}

/* Resend what the broker missed, oldest first, dropping whatever went stale while it was away */
static void flushEventQueue()
{
  while (event_queue_count(&eventQueue) > 0)
  {
    const char *line = event_queue_peek(&eventQueue);

    if (event_queue_front_expired(&eventQueue, millis()))
    {
      Serial.printf("[replay] Older than %u ms, dropped: %s\n", EVENT_QUEUE_MAX_AGE_MS, line);
    }
    else if (!event_queue_retry_due(&eventQueue, millis()))
    {
      return; /* Still backing off from a refused publish */
    }
    else if (mqttClient.publish(MQTT_TOPIC_EVENTS, line, false))
    {
      Serial.printf("[replay -> MQTT %s] %s (OK)\n", MQTT_TOPIC_EVENTS, line);
    }
    else
    {
      /* Refused again: leave it queued and wait before the next try */
      event_queue_note_failure(&eventQueue, millis());
      return;
    }

    event_queue_pop(&eventQueue);
  }
}

/* ---- Backend HTTPS helpers (ADRs 0009, 0011; never logs DEVICE_TOKEN) ---- */

static void logBackendTlsError(const char *context)
{
#if BACKEND_USE_TLS
  char tlsErr[128];
  int tlsCode = backendClient.lastError(tlsErr, sizeof(tlsErr));
  if (tlsCode != 0)
  {
    Serial.printf("[HTTPS %s] TLS verification/connection error (%d): %s\n", context, tlsCode, tlsErr);
  }
#else
  (void)context;
#endif
}

static bool hasDeviceAuthConfig(const char *context)
{
  if (WiFi.status() != WL_CONNECTED)
  {
    Serial.printf("[HTTPS %s] Refused: Wi-Fi is not connected\n", context);
    return false;
  }
  if (DEVICE_TOKEN[0] == '\0')
  {
    Serial.printf("[HTTPS %s] Refused: DEVICE_TOKEN is empty in config.h\n", context);
    return false;
  }
  if (BACKEND_URL[0] == '\0')
  {
    Serial.printf("[HTTPS %s] Refused: BACKEND_URL is empty in config.h\n", context);
    return false;
  }
  return true;
}

static void addDeviceAuthHeader(HTTPClient &http)
{
  /* Constructed locally and never printed to Serial (ADR 0011) */
  String auth = String("Bearer ") + DEVICE_TOKEN;
  http.addHeader("Authorization", auth);
}

static bool uploadTakeToBackend(int32_t slot, int take, const char *csvBuf, size_t csvLen)
{
  if (!hasDeviceAuthConfig("PUT"))
  {
    return false;
  }

  String url = String(BACKEND_URL) + "/api/device/enrolment-recordings/" + String((long)slot) + "/" + String(take);
  HTTPClient http;
  http.useHTTP10(true); /* Prevent Transfer-Encoding: chunked so getStreamPtr() yields raw JSON bytes */
  http.setConnectTimeout(HTTP_CONNECT_TIMEOUT_MS);
  http.setTimeout(HTTP_TIMEOUT_MS);
  http.setReuse(false);

  if (!http.begin(backendClient, url))
  {
    Serial.printf("[HTTPS PUT] Failed to initialize client for slot %ld take %d\n", (long)slot, take);
    logBackendTlsError("PUT");
    return false;
  }

  addDeviceAuthHeader(http);
  http.addHeader("Content-Type", "text/csv");

  int httpCode = http.PUT((uint8_t *)csvBuf, csvLen);
  if (httpCode <= 0)
  {
    Serial.printf("[HTTPS PUT] Failed for slot %ld take %d: %s (%d)\n",
                  (long)slot, take, http.errorToString(httpCode).c_str(), httpCode);
    logBackendTlsError("PUT");
    http.end();
    return false;
  }

  if (httpCode == 200)
  {
    Serial.printf("[HTTPS PUT] Stored slot %ld take %d (%u bytes, HTTP 200)\n",
                  (long)slot, take, (unsigned)csvLen);
    http.end();
    return true;
  }

  String errBody = http.getString();
  if (errBody.length() > 160)
  {
    errBody = errBody.substring(0, 160);
  }
  if (httpCode == 401 || httpCode == 403)
  {
    Serial.printf("[HTTPS PUT] Authentication rejected (HTTP %d) for slot %ld take %d: %s\n",
                  httpCode, (long)slot, take, errBody.c_str());
  }
  else
  {
    Serial.printf("[HTTPS PUT] Backend rejected slot %ld take %d (HTTP %d): %s\n",
                  (long)slot, take, httpCode, errBody.c_str());
  }
  http.end();
  return false;
}

static void sendRecReply(int32_t slot, int take, bool ok, const char *origin)
{
  char reply[32];
  snprintf(reply, sizeof(reply), "REC %s %ld %d", ok ? "OK" : "FAIL", (long)slot, take);
  STM32Serial.print(reply);
  STM32Serial.print('\n');
  Serial.printf("[BULK -> %s] %s\n", origin, reply);
}

/* ---- Rebuild download (Backend HTTPS GET -> Interface 4 bulk TX to STM32) ---- */

static bool rebuildRestartRequested = false;

static bool waitForRecAck(int32_t expectedSlot, int expectedTake, bool allowUsbAck)
{
  uint32_t startMs = millis();
  char ackBuf[64];
  size_t ackLen = 0;
  bool ackOverflow = false;
  char usbAckBuf[64];
  size_t usbAckLen = 0;
  bool usbAckOverflow = false;

  while ((uint32_t)(millis() - startMs) < BULK_ACK_TIMEOUT_MS)
  {
    if (mqttClient.connected())
    {
      mqttClient.loop();
    }

    /* Check STM32 UART (and USB Serial during standalone bench tests) */
    for (int src = 0; src < (allowUsbAck ? 2 : 1); src++)
    {
      Stream &st = (src == 0) ? (Stream &)STM32Serial : (Stream &)Serial;
      char *buf = (src == 0) ? ackBuf : usbAckBuf;
      size_t &len = (src == 0) ? ackLen : usbAckLen;
      bool &ovf = (src == 0) ? ackOverflow : usbAckOverflow;

      while (st.available() > 0)
      {
        int ch = st.read();
        if (ch < 0)
        {
          break;
        }
        if (ch == '\n' || ch == '\r')
        {
          if (ovf)
          {
            len = 0;
            ovf = false;
          }
          else if (len > 0)
          {
            buf[len] = '\0';
            while (len > 0 && (buf[len - 1] == ' ' || buf[len - 1] == '\t'))
            {
              buf[--len] = '\0';
            }
            int32_t ackSlot = 0;
            int ackTake = 0;
            int isOk = 0;
            if (bulk_parse_rec_ack(buf, &ackSlot, &ackTake, &isOk) &&
                ackSlot == expectedSlot && ackTake == expectedTake)
            {
              Serial.printf("[REBUILD] Received %s\n", buf);
              return isOk != 0;
            }
            if (src == 0 && strcmp(buf, "REBUILD") == 0)
            {
              /* STM32 reset mid-run and erased its store: abandon this run so it ends in
                 REBUILD FAIL and the STM32 asks again for everyone. */
              Serial.println("[REBUILD] STM32 requested a new rebuild; abandoning this run");
              rebuildRestartRequested = true;
              return false;
            }
            len = 0;
          }
        }
        else if (!ovf)
        {
          if (len + 1 < 64)
          {
            buf[len++] = (char)ch;
          }
          else
          {
            len = 0;
            ovf = true;
          }
        }
      }
    }

    delay(1);
  }

  Serial.printf("[REBUILD] Timed out waiting %u ms for REC OK %ld %d\n",
                BULK_ACK_TIMEOUT_MS, (long)expectedSlot, expectedTake);
  return false;
}

typedef struct
{
  bool allowUsbAck;
} RebuildTxCtx;

static int sendOneRebuildTake(int32_t slot, int take, char *csvBuf, size_t csvLen, void *rawCtx)
{
  RebuildTxCtx *ctx = (RebuildTxCtx *)rawCtx;
  size_t txLen = 0;
  int rows = 0;
  uint32_t crc32 = 0;

  if (bulk_prepare_tx_take(csvBuf, csvLen, csvBuf, BULK_TAKE_BUF_SIZE, &txLen, &rows, &crc32) != 0)
  {
    Serial.printf("[REBUILD] Invalid recording CSV from backend for slot %ld take %d\n", (long)slot, take);
    return -1;
  }

  char headerLine[48];
  char endLine[24];
  snprintf(headerLine, sizeof(headerLine), "REC %ld %d %d\n", (long)slot, take, rows);
  snprintf(endLine, sizeof(endLine), "END %08lx\n", (unsigned long)crc32);

  for (int attempt = 0; attempt <= BULK_MAX_RETRIES; attempt++)
  {
    if (attempt > 0)
    {
      Serial.printf("[REBUILD] Retrying slot %ld take %d (retry %d/%d)\n",
                    (long)slot, take, attempt, BULK_MAX_RETRIES);
    }

    /* Single-threaded sketch: mqttClient.loop() only runs in loop() and waitForRecAck(), so
       OPEN / FORGET cannot arrive mid-take between REC and END (STRUCTURE.md). */
    STM32Serial.print(headerLine);
    STM32Serial.write((const uint8_t *)csvBuf, txLen);
    STM32Serial.print(endLine);
    STM32Serial.flush();

    if (ctx->allowUsbAck)
    {
      Serial.printf("[REBUILD -> STM32] %s[... %d rows, %u bytes ...]\n[REBUILD -> STM32] %s",
                    headerLine, rows, (unsigned)txLen, endLine);
    }
    else
    {
      Serial.printf("[REBUILD -> STM32] Sent slot %ld take %d (%d rows, crc=%08lx)\n",
                    (long)slot, take, rows, (unsigned long)crc32);
    }

    if (waitForRecAck(slot, take, ctx->allowUsbAck))
    {
      return 0;
    }
    if (rebuildRestartRequested)
    {
      return -1;
    }
  }

  Serial.printf("[REBUILD] Failed slot %ld take %d after %d retries\n",
                (long)slot, take, BULK_MAX_RETRIES);
  return -1;
}

static void sendRebuildResult(bool ok)
{
  const char *msg = ok ? "REBUILD DONE" : "REBUILD FAIL";
  STM32Serial.print(msg);
  STM32Serial.print('\n');
  Serial.printf("[REBUILD -> STM32] %s\n", msg);
}

static void runRebuildDownload(const char *origin)
{
  Serial.printf("[REBUILD] Requested by %s\n", origin);
  rebuildRestartRequested = false;
  if (!hasDeviceAuthConfig("GET"))
  {
    sendRebuildResult(false);
    return;
  }

  String url = String(BACKEND_URL) + "/api/device/enrolment-recordings";
  HTTPClient http;
  http.useHTTP10(true); /* Prevent Transfer-Encoding: chunked so getStreamPtr() yields raw JSON bytes */
  http.setConnectTimeout(HTTP_CONNECT_TIMEOUT_MS);
  http.setTimeout(HTTP_TIMEOUT_MS);
  http.setReuse(false);

  if (!http.begin(backendClient, url))
  {
    Serial.println("[HTTPS GET] Failed to initialize client for rebuild download");
    logBackendTlsError("GET");
    sendRebuildResult(false);
    return;
  }

  addDeviceAuthHeader(http);
  int httpCode = http.GET();
  if (httpCode <= 0)
  {
    Serial.printf("[HTTPS GET] Rebuild request failed: %s (%d)\n",
                  http.errorToString(httpCode).c_str(), httpCode);
    logBackendTlsError("GET");
    http.end();
    sendRebuildResult(false);
    return;
  }

  if (httpCode != 200)
  {
    String errBody = http.getString();
    if (errBody.length() > 160)
    {
      errBody = errBody.substring(0, 160);
    }
    if (httpCode == 401 || httpCode == 403)
    {
      Serial.printf("[HTTPS GET] Authentication rejected (HTTP %d): %s\n", httpCode, errBody.c_str());
    }
    else
    {
      Serial.printf("[HTTPS GET] Backend error (HTTP %d): %s\n", httpCode, errBody.c_str());
    }
    http.end();
    sendRebuildResult(false);
    return;
  }

  RebuildTxCtx txCtx;
  txCtx.allowUsbAck = (strcmp(origin, "USB") == 0);

  EnrolmentJsonStream jsonStream;
  ejs_init(&jsonStream, takeBuf, sizeof(takeBuf), sendOneRebuildTake, &txCtx);

  WiFiClient *stream = http.getStreamPtr();
  int remaining = http.getSize(); /* -1 if chunked/unknown */
  uint8_t chunk[256];
  uint32_t lastReadMs = millis();
  bool ok = true;

  while ((http.connected() || stream->available() > 0) && (remaining > 0 || remaining == -1))
  {
    size_t avail = stream->available();
    if (avail > 0)
    {
      size_t toRead = avail < sizeof(chunk) ? avail : sizeof(chunk);
      if (remaining > 0 && (int)toRead > remaining)
      {
        toRead = (size_t)remaining;
      }
      int n = stream->readBytes(chunk, toRead);
      if (n > 0)
      {
        lastReadMs = millis();
        if (remaining > 0)
        {
          remaining -= n;
        }
        for (int i = 0; i < n; i++)
        {
          if (ejs_feed_byte(&jsonStream, (char)chunk[i]) != 0)
          {
            Serial.println("[REBUILD] Aborted during stream parse or STM32 transfer");
            ok = false;
            break;
          }
        }
        if (!ok || ejs_is_done(&jsonStream))
        {
          break;
        }
      }
    }
    else
    {
      if ((uint32_t)(millis() - lastReadMs) > HTTP_STREAM_STALL_MS)
      {
        Serial.println("[HTTPS GET] Stream stalled before completion");
        ok = false;
        break;
      }
      if (mqttClient.connected())
      {
        mqttClient.loop();
      }
      delay(1);
    }
  }

  http.end();

  if (ok && !ejs_is_done(&jsonStream))
  {
    Serial.println("[HTTPS GET] Truncated JSON response from backend");
    ok = false;
  }

  if (ok)
  {
    Serial.printf("[REBUILD] Completed cleanly (%d takes transferred)\n", jsonStream.total_takes);
  }
  sendRebuildResult(ok);
  if (ok)
  {
    publishWandEvent("REBUILD DONE", "REBUILD");
    if (mqttClient.connected())
    {
      /* The broker resends the retained list (MQTT 3.1.1 s3.8.4), so a FORGET for a slot
         deleted mid-rebuild lands after its takes rather than before them. */
      mqttClient.subscribe(MQTT_TOPIC_RETIRED, 1);
    }
  }
}

/* ---- Line router for STM32 UART and USB Serial ---- */

static void handleWandLine(const char *rawLine, const char *origin)
{
  char line[64];
  size_t len = strlen(rawLine);
  if (len >= sizeof(line))
  {
    len = sizeof(line) - 1;
  }
  memcpy(line, rawLine, len);
  line[len] = '\0';

  /* Trim trailing CR/spaces */
  while (len > 0 && (line[len - 1] == '\r' || line[len - 1] == ' ' || line[len - 1] == '\t'))
  {
    line[--len] = '\0';
  }
  if (len == 0)
  {
    return;
  }

  /* 1. Bulk upload framing (REC <slot> <take> <rows> ... END <crc32>) */
  BulkRxResult rxRes = bulk_rx_feed_line(&bulkRx, line, millis());
  if (rxRes == BULK_RX_IN_PROGRESS)
  {
    return;
  }
  if (rxRes == BULK_RX_FAIL)
  {
    Serial.printf("[%s] Bulk receive failed for slot %ld take %d\n",
                  origin, (long)bulkRx.result_slot, bulkRx.result_take);
    sendRecReply(bulkRx.result_slot, bulkRx.result_take, false, origin);
    return;
  }
  if (rxRes == BULK_RX_COMPLETE)
  {
    /* Answer REC OK only once the backend has stored the take (STRUCTURE.md, ADR 0009) */
    bool stored = uploadTakeToBackend(bulkRx.result_slot, bulkRx.result_take, takeBuf, bulkRx.buf_len);
    sendRecReply(bulkRx.result_slot, bulkRx.result_take, stored, origin);
    return;
  }

  /* 2. Rebuild download trigger (STM32 requests every enrolled slot's takes) */
  if (strcmp(line, "REBUILD") == 0)
  {
    runRebuildDownload(origin);
    return;
  }

  /* 3. Standard Interface 4 events forwarded to MQTT wand/events */
  if (!isValidProtocolLine(line))
  {
    Serial.printf("[%s] Ignored unknown line: %s\n", origin, line);
    return;
  }

  publishWandEvent(line, origin);
}

static void pollStreamLines(
    Stream &stream,
    char *buf,
    size_t bufSize,
    size_t &len,
    bool &overflow,
    const char *origin)
{
  while (stream.available() > 0)
  {
    int ch = stream.read();
    if (ch < 0)
    {
      break;
    }
    if (ch == '\n' || ch == '\r')
    {
      if (overflow)
      {
        Serial.printf("[%s] Discarded over-long line (>= %u bytes)\n", origin, (unsigned)bufSize);
        bulk_rx_mark_invalid(&bulkRx, millis());
        len = 0;
        overflow = false;
      }
      else if (len > 0)
      {
        buf[len] = '\0';
        handleWandLine(buf, origin);
        len = 0;
      }
    }
    else if (!overflow)
    {
      if (len + 1 < bufSize)
      {
        buf[len++] = (char)ch;
      }
      else
      {
        /* Line reached buffer limit: discard every byte until the next newline */
        len = 0;
        overflow = true;
      }
    }
  }
}

static void onMqttMessage(char *topic, byte *payload, unsigned int length)
{
  /* ADR 0012: read wand/retired directly from payload without truncating into a 64-byte buffer */
  if (strcmp(topic, MQTT_TOPIC_RETIRED) == 0)
  {
    Serial.printf("[MQTT %s] Received retired slot list (%u bytes)\n", topic, length);
    bulk_parse_retired_slots(payload, length, onRetiredSlot, nullptr);
    return;
  }

  char msg[64];
  unsigned int copyLen = length < (sizeof(msg) - 1) ? length : (sizeof(msg) - 1);
  memcpy(msg, payload, copyLen);
  msg[copyLen] = '\0';

  /* Trim trailing whitespace */
  while (copyLen > 0 &&
         (msg[copyLen - 1] == '\n' || msg[copyLen - 1] == '\r' || msg[copyLen - 1] == ' '))
  {
    msg[--copyLen] = '\0';
  }

  Serial.printf("[MQTT %s] %s\n", topic, msg);

  /* The STM32 checks ENROL <slot> strictly too; this only keeps junk off the wire */
  if (strcmp(topic, MQTT_TOPIC_CMD) == 0 &&
      (strcmp(msg, "OPEN") == 0 || strcmp(msg, "ENROL STOP") == 0 ||
       (strncmp(msg, "ENROL ", 6) == 0 && isDigits(msg + 6))))
  {
    emitDownwardCmdNow(msg);
  }
}

static void ensureWifiConnected()
{
  if (WiFi.status() == WL_CONNECTED)
  {
    if (!wifiWasConnected)
    {
      wifiWasConnected = true;
      Serial.printf("[WiFi] Connected! IP=%s\n", WiFi.localIP().toString().c_str());
    }
    return;
  }

  if (wifiWasConnected)
  {
    wifiWasConnected = false;
    Serial.println("[WiFi] Disconnected, waiting to reconnect...");
  }

  unsigned long now = millis();
  if (wifiStarted && (now - lastWifiRetryMs < WIFI_RETRY_INTERVAL_MS))
  {
    return;
  }

  lastWifiRetryMs = now;
  if (wifiStarted)
  {
    WiFi.disconnect(false);
    delay(100);
  }
  wifiStarted = true;

  Serial.printf("[WiFi] Connecting to %s...\n", WIFI_SSID);
  WiFi.mode(WIFI_STA);
  WiFi.setAutoReconnect(true);
  WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
}

static void ensureMqttConnected()
{
  if (WiFi.status() != WL_CONNECTED || mqttClient.connected())
  {
    return;
  }

  unsigned long now = millis();
  if (now - lastMqttRetryMs < RETRY_INTERVAL_MS)
  {
    return;
  }
  lastMqttRetryMs = now;

  String clientId = "airpin-esp32-" + String((uint32_t)(ESP.getEfuseMac() & 0xFFFFFFFF), HEX);
  Serial.printf("[MQTT] Connecting to %s:%d as %s...\n", MQTT_HOST, MQTT_PORT, clientId.c_str());

  /* LWT: broker automatically publishes retained "offline" if ESP32 disconnects unexpectedly */
  bool connected = mqttClient.connect(
      clientId.c_str(),
      MQTT_USERNAME,
      MQTT_PASSWORD,
      MQTT_TOPIC_STATUS,
      1,
      true,
      "offline");

  if (connected)
  {
    Serial.println("[MQTT] Connected!");
    mqttClient.publish(MQTT_TOPIC_STATUS, "online", true);
    mqttClient.subscribe(MQTT_TOPIC_CMD, 1);
    mqttClient.subscribe(MQTT_TOPIC_RETIRED, 1);
    Serial.printf("[MQTT] Published online -> %s, subscribed -> %s, %s\n",
                  MQTT_TOPIC_STATUS, MQTT_TOPIC_CMD, MQTT_TOPIC_RETIRED);
  }
  else
  {
    Serial.printf("[MQTT] Failed (rc=%d), retrying in %lu ms\n",
                  mqttClient.state(), RETRY_INTERVAL_MS);
#if MQTT_USE_TLS
    char tlsErr[128];
    int tlsCode = netClient.lastError(tlsErr, sizeof(tlsErr));
    if (tlsCode != 0)
    {
      Serial.printf("[MQTT] TLS verification error (%d): %s\n", tlsCode, tlsErr);
    }
#endif
  }
}

void setup()
{
  event_queue_init(&eventQueue);
  bulk_rx_init(&bulkRx, takeBuf, sizeof(takeBuf));

  Serial.begin(115200);
  delay(500);
  Serial.println("\n=== Air PIN Gesture Lock — ESP32-S3 Bridge ===");

  /* The default 256 bytes is 22 ms at 115200: a slow MQTT publish of TRY ... AGREED right before take 1
   * would overrun it (it must be set before begin) */
  STM32Serial.setRxBufferSize(1024);
  STM32Serial.begin(STM32_UART_BAUD, SERIAL_8N1, STM32_UART_RX_PIN, STM32_UART_TX_PIN);
  Serial.printf("[UART] STM32 link ready on TX=%d, RX=%d @ %d baud\n",
                STM32_UART_TX_PIN, STM32_UART_RX_PIN, STM32_UART_BAUD);

#if MQTT_USE_TLS
  /* Verify the MQTT broker's TLS certificate against the configured root CA */
  netClient.setCACert(MQTT_CA_CERT);
#endif

#if BACKEND_USE_TLS
  /* Verify the backend host's TLS certificate against BACKEND_CA_CERT (ADR 0009) */
  backendClient.setCACert(BACKEND_CA_CERT);
  backendClient.setHandshakeTimeout(3); /* seconds; keeps a whole PUT under the STM32's 10 s REC ack window */
#endif

  mqttClient.setBufferSize(MQTT_PACKET_BUFFER_SIZE);
  mqttClient.setServer(MQTT_HOST, MQTT_PORT);
  mqttClient.setCallback(onMqttMessage);
  mqttClient.setKeepAlive(30);

  ensureWifiConnected();
}

void loop()
{
  ensureWifiConnected();
  if (!bulk_rx_is_active(&bulkRx))
  {
    ensureMqttConnected();
  }

  if (mqttClient.connected())
  {
    mqttClient.loop();
    flushEventQueue();
  }

  /* Enforce the 3-second inter-line timeout while receiving an enrolment take */
  if (bulk_rx_check_timeout(&bulkRx, millis()))
  {
    Serial.printf("[BULK] Timed out waiting %u ms for END (slot %ld take %d)\n",
                  BULK_RX_TIMEOUT_MS, (long)bulkRx.result_slot, bulkRx.result_take);
    sendRecReply(bulkRx.result_slot, bulkRx.result_take, false, "STM32");
  }

  /* Read protocol lines from physical STM32 UART */
  pollStreamLines(
      STM32Serial, stm32LineBuf, sizeof(stm32LineBuf), stm32LineLen, stm32LineOverflow, "STM32");

  /* Also allow standalone testing by typing protocol lines into Arduino Serial Monitor */
  pollStreamLines(
      Serial, usbLineBuf, sizeof(usbLineBuf), usbLineLen, usbLineOverflow, "USB");
}
