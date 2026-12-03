/*
 * Air PIN Gesture Lock — ESP32-S3 UART <-> MQTT Bridge (Arduino IDE)
 *
 * Protocol (STRUCTURE.md interface 4, 115200 8N1, one line per message):
 *   STM32 -> ESP32 -> MQTT (wand/events):
 *     GESTURE <id>     (plain int; -1 means unsure, per ADR 0001)
 *     UNLOCK OK
 *     UNLOCK FAIL
 *
 *   MQTT (wand/cmd) -> ESP32 -> STM32:
 *     OPEN             (remote unlock from web dashboard)
 *
 *   ESP32 -> MQTT (wand/status, retained + LWT):
 *     online / offline
 *
 * Standalone testing without STM32:
 *   Open Arduino IDE Serial Monitor at 115200 baud (Newline) and type:
 *     GESTURE 2
 *     GESTURE -1
 *     UNLOCK OK
 *     UNLOCK FAIL
 *   Lines typed into USB Serial are treated identically to STM32 UART lines.
 */

#include <WiFi.h>
#include <WiFiClientSecure.h>
#include <PubSubClient.h>

#include "config.h"
#include "event_queue.h"

HardwareSerial STM32Serial(1);

#if MQTT_USE_TLS
WiFiClientSecure netClient;
#else
WiFiClient netClient;
#endif

PubSubClient mqttClient(netClient);

static char stm32LineBuf[64];
static size_t stm32LineLen = 0;
static bool stm32LineOverflow = false;

static char usbLineBuf[64];
static size_t usbLineLen = 0;
static bool usbLineOverflow = false;

static EventQueue eventQueue;

static unsigned long lastWifiRetryMs = 0;
static unsigned long lastMqttRetryMs = 0;
static bool wifiStarted = false;
static bool wifiWasConnected = false;
static const unsigned long WIFI_RETRY_INTERVAL_MS = 15000;
static const unsigned long RETRY_INTERVAL_MS = 3000;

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

static bool isValidProtocolLine(const char *line)
{
  if (strcmp(line, "UNLOCK OK") == 0 || strcmp(line, "UNLOCK FAIL") == 0 ||
      strcmp(line, "NO MATCH") == 0 || strcmp(line, "UNSURE") == 0)
  {
    return true;
  }

  /* Match "GESTURE <signed integer>" (including -1 for unsure, ADR 0001) */
  if (strncmp(line, "GESTURE ", 8) == 0)
  {
    const char *p = line + 8;
    return isDigits(*p == '-' ? p + 1 : p);
  }

  /* Match "MATCH <slot>", a plain non-negative int (ADR 0008) */
  if (strncmp(line, "MATCH ", 6) == 0)
  {
    return isDigits(line + 6);
  }

  return false;
}

static void queueForReplay(const char *line, const char *origin)
{
  int lostOldest = event_queue_push(&eventQueue, line, millis());
  if (lostOldest)
  {
    Serial.printf("[%s] Replay queue full, oldest event lost\n", origin);
  }
  Serial.printf("[%s] Queued for replay: %s\n", origin, line);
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

  if (!isValidProtocolLine(line))
  {
    Serial.printf("[%s] Ignored unknown line: %s\n", origin, line);
    return;
  }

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

  if (strcmp(topic, MQTT_TOPIC_CMD) == 0 && strcmp(msg, "OPEN") == 0)
  {
    STM32Serial.print("OPEN\n");
    Serial.println("[CMD -> STM32] OPEN");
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
    Serial.printf("[MQTT] Published online -> %s, subscribed -> %s\n",
                  MQTT_TOPIC_STATUS, MQTT_TOPIC_CMD);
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

  Serial.begin(115200);
  delay(500);
  Serial.println("\n=== Air PIN Gesture Lock — ESP32-S3 Bridge ===");

  STM32Serial.begin(STM32_UART_BAUD, SERIAL_8N1, STM32_UART_RX_PIN, STM32_UART_TX_PIN);
  Serial.printf("[UART] STM32 link ready on TX=%d, RX=%d @ %d baud\n",
                STM32_UART_TX_PIN, STM32_UART_RX_PIN, STM32_UART_BAUD);

#if MQTT_USE_TLS
  /* Verify the MQTT broker's TLS certificate against the configured root CA */
  netClient.setCACert(MQTT_CA_CERT);
#endif

  mqttClient.setServer(MQTT_HOST, MQTT_PORT);
  mqttClient.setCallback(onMqttMessage);
  mqttClient.setKeepAlive(30);

  ensureWifiConnected();
}

void loop()
{
  ensureWifiConnected();
  ensureMqttConnected();

  if (mqttClient.connected())
  {
    mqttClient.loop();
    flushEventQueue();
  }

  /* Read protocol lines from physical STM32 UART */
  pollStreamLines(
      STM32Serial, stm32LineBuf, sizeof(stm32LineBuf), stm32LineLen, stm32LineOverflow, "STM32");

  /* Also allow standalone testing by typing protocol lines into Arduino Serial Monitor */
  pollStreamLines(
      Serial, usbLineBuf, sizeof(usbLineBuf), usbLineLen, usbLineOverflow, "USB");
}
