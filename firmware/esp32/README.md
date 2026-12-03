# ESP32-S3 UART ↔ MQTT Bridge (Arduino IDE)

This sketch connects the **STM32 Nucleo-F411RE** to the FastAPI backend and React web dashboard over **EMQX Cloud / HiveMQ Cloud MQTT (TLS)**.

## 1. Arduino IDE Setup (One-Time)

1. Install [Arduino IDE 2.x](https://www.arduino.cc/en/software).
2. Add ESP32 board support:
   - Open **File → Preferences → Additional Boards Manager URLs** and add:
     `https://espressif.github.io/arduino-esp32/package_esp32_index.json`
   - Open **Tools → Board → Boards Manager**, search **`esp32`** (by Espressif Systems), and click **Install**.
3. Install MQTT library:
   - Open **Tools → Manage Libraries**, search **`PubSubClient`** (by Nick O'Leary), and click **Install**.

## 2. Configure Wi-Fi, EMQX Cloud & Broker CA Certificate

1. Copy `esp32_bridge/config.example.h` to `esp32_bridge/config.h` (`config.h` is gitignored).
2. Fill in:
   - `WIFI_SSID` / `WIFI_PASSWORD` — **use a 2.4 GHz mobile hotspot** (on iPhone, enable **Maximize Compatibility**; avoid university WPA2-Enterprise `eduroam`).
   - `MQTT_HOST`, `MQTT_PORT` (`8883`), `MQTT_USERNAME`, `MQTT_PASSWORD` — use the exact same EMQX Cloud credentials as `backend/.env`.
3. Verify `MQTT_CA_CERT`:
   - `config.example.h` ships with the **DigiCert Global Root G2** CA certificate used by EMQX Cloud Serverless.
   - To download the latest CA certificate directly from EMQX Cloud: open **EMQX Cloud Console → EMQX Brokers → `<your broker>` → Overview** and click the download icon next to **CA Certificate** (`emqxsl-ca.crt`), then paste the PEM contents into `MQTT_CA_CERT` in `config.h`.
   - The sketch calls `netClient.setCACert(MQTT_CA_CERT)` so connections to a broker with an untrusted certificate are rejected and logged with `[MQTT] TLS verification error (...)`.

## 3. Flash to ESP32-S3

1. Open `firmware/esp32/esp32_bridge/esp32_bridge.ino` in Arduino IDE.
2. Select **Tools → Board → esp32 → ESP32S3 Dev Module**.
3. Enable **Tools → USB CDC On Boot → Enabled** (so USB Serial Monitor prints logs on ESP32-S3).
4. Select the ESP32-S3 COM port under **Tools → Port** and click **Upload**.

## 4. Wiring to STM32 Nucleo-F411RE (3.3 V Logic)

> Never use `USART2` on the STM32 (it stays reserved for ST-LINK USB serial).

| ESP32-S3 Pin | Connects To (Nucleo-F411RE) | Notes |
| :--- | :--- | :--- |
| `GPIO 17` (`STM32_UART_TX_PIN`) | `PA10` (`USART1_RX`) | Cross TX → RX |
| `GPIO 18` (`STM32_UART_RX_PIN`; `GPIO 16` on DevKit V1) | `PA9` (`USART1_TX`) | Cross RX → TX |
| `GND` | `GND` | Common ground required |

## 5. Standalone Test (Without STM32)

1. Open **Tools → Serial Monitor**, set baud rate to **`115200`** and line ending to **`Newline`**.
2. Wait until you see `[MQTT] Connected!` — the React dashboard should immediately show **ESP32-S3 Bridge: Online**.
3. Type any protocol message and press Enter:
   - `GESTURE 0`, `GESTURE 2` → adds masked dots (`● ●`) while **Start Gesture Input** is active on the web.
   - `GESTURE -1` → triggers the *"Gesture unclear (-1)"* warning on the web without adding a dot.
   - `UNLOCK OK` / `UNLOCK FAIL` → logs a hardware unlock event to PostgreSQL and updates the live dashboard table.
4. Click **Remote Unlock** on the React dashboard → Serial Monitor prints `[CMD -> STM32] OPEN` and ESP32 emits `OPEN\n` on `GPIO 17`.

## 6. Check the Event Replay Queue

`wand/events` publishes at QoS 0, so the sketch buffers events the broker will not take and resends them on reconnect, but only while they are under five seconds old ([ADR 0010](../../docs/adr/0010-wand-events-are-replayed-only-while-fresh.md)).

1. Turn the hotspot off, wait for `[MQTT] Connecting to ...` to start failing, then type `UNLOCK OK` → Serial Monitor prints `[USB] Queued for replay: UNLOCK OK`.
2. Turn it back on. If the ESP32 is publishing again **within five seconds of that line being typed**, Serial Monitor prints `[replay -> MQTT wand/events] UNLOCK OK (OK)` and the row appears in the dashboard's unlock log.
3. Otherwise it prints `[replay] Older than 5000 ms, dropped: UNLOCK OK` and no row appears. That loss is deliberate: the log stores the arrival time, so a late replay would be dated wrong.

The five seconds run from when the event was queued, not from when the hotspot returns, and a Wi-Fi reconnect plus the TLS handshake can use most of it. So expect step 3 for a Wi-Fi drop and step 2 for a broker that merely blinks; raise `EVENT_QUEUE_MAX_AGE_MS` in `esp32_bridge/event_queue.h` if the hardware says the window is too tight.

The queue holds eight events and drops the oldest when full. To run its PC test, from `firmware/esp32`:

```
gcc -Wall -Wextra -Iesp32_bridge test/test_event_queue.c -o test_event_queue.exe
./test_event_queue.exe
```
