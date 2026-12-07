# ESP32-S3 UART ↔ MQTT & HTTPS Bridge (Arduino IDE)

This sketch connects the **STM32 Nucleo-F411RE** to the FastAPI backend and React web dashboard over **EMQX Cloud / HiveMQ Cloud MQTT (TLS)** for live lock events and over **HTTPS** for enrolment recording uploads and rebuild downloads ([ADR 0009](../../docs/adr/0009-enrolment-recordings-travel-as-the-collect-csv.md), [ADR 0011](../../docs/adr/0011-the-lock-holds-one-random-device-token.md), [ADR 0012](../../docs/adr/0012-the-lock-forgets-a-deleted-user-from-a-retained-list.md)).

## 1. Arduino IDE Setup (One-Time)

1. Install [Arduino IDE 2.x](https://www.arduino.cc/en/software).
2. Add ESP32 board support:
   - Open **File → Preferences → Additional Boards Manager URLs** and add:
     `https://espressif.github.io/arduino-esp32/package_esp32_index.json`
   - Open **Tools → Board → Boards Manager**, search **`esp32`** (by Espressif Systems), and click **Install**.
3. Install MQTT library:
   - Open **Tools → Manage Libraries**, search **`PubSubClient`** (by Nick O'Leary), and click **Install**.
   - *(No extra JSON or HTTP library is required: `HTTPClient` and `WiFiClientSecure` come with the `esp32` board package, and enrolment JSON is streamed directly into a single-take buffer.)*

## 2. Configure Wi-Fi, MQTT, Backend HTTPS & Device Credential

1. Copy `esp32_bridge/config.example.h` to `esp32_bridge/config.h` (`config.h` is gitignored).
2. **Wi-Fi & MQTT:**
   - `WIFI_SSID` / `WIFI_PASSWORD` — **use a 2.4 GHz mobile hotspot** (on iPhone, enable **Maximize Compatibility**; avoid university WPA2-Enterprise `eduroam`).
   - `MQTT_HOST`, `MQTT_PORT` (`8883`), `MQTT_USERNAME`, `MQTT_PASSWORD` — use the exact same EMQX Cloud credentials as `backend/.env`.
   - `MQTT_CA_CERT` — `config.example.h` ships with the **DigiCert Global Root G2** CA certificate used by EMQX Cloud Serverless. Download the latest PEM from **EMQX Cloud Console → EMQX Brokers → `<your broker>` → Overview → CA Certificate** if your broker uses a different root CA.
   - `MQTT_TOPIC_RETIRED` (`"wand/retired"`) — subscribed at QoS 1 alongside `wand/cmd`; each space-separated retired slot is forwarded to the STM32 as `FORGET <slot>`.
3. **Backend HTTPS URL & Root CA (`BACKEND_URL`, `BACKEND_USE_TLS`, `BACKEND_CA_CERT`):**
   - Set `BACKEND_URL` to your FastAPI backend origin with no trailing slash (e.g. `https://airpin-api.example.com`).
   - Keep `BACKEND_USE_TLS` at `1` for HTTPS. Paste the root CA certificate (PEM) of your backend host into `BACKEND_CA_CERT` — this need not match `MQTT_CA_CERT` (for example, Let's Encrypt uses ISRG Root X1 while EMQX Cloud uses DigiCert Global Root G2).
   - TLS or authentication failures are logged explicitly on Serial (`[HTTPS ...] TLS verification/connection error` / `Authentication rejected (HTTP 401)`) and are never retried silently.
   - *(For local bench testing against `uvicorn` on a lab LAN without TLS, set `BACKEND_USE_TLS` to `0` and `BACKEND_URL` to `http://<pc-lan-ip>:8000`.)*
4. **Lock Device Credential (`DEVICE_TOKEN`):**
   - Generate a random 32-byte token and its SHA-256 hash:
     ```bash
     python -c "import secrets, hashlib; t=secrets.token_urlsafe(32); print('DEVICE_TOKEN:', t); print('DEVICE_TOKEN_SHA256:', hashlib.sha256(t.encode()).hexdigest())"
     ```
   - Put `DEVICE_TOKEN` in `firmware/esp32/esp32_bridge/config.h` and `DEVICE_TOKEN_SHA256` in `backend/.env`.
   - The sketch sends `Authorization: Bearer <DEVICE_TOKEN>` **only** to `/api/device/` endpoints and **never** prints `DEVICE_TOKEN` to Serial.

## 3. Flash to ESP32-S3

1. Open `firmware/esp32/esp32_bridge/esp32_bridge.ino` in Arduino IDE.
2. Select **Tools → Board → esp32 → ESP32S3 Dev Module** *(or **ESP32 Dev Module** on DevKit V1)*.
3. Enable **Tools → USB CDC On Boot → Enabled** (so USB Serial Monitor prints logs on ESP32-S3).
4. Select the ESP32 COM port under **Tools → Port** and click **Upload**.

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
   - `UNLOCK OK` / `UNLOCK FAIL` → logs a hardware unlock event to PostgreSQL and updates the live dashboard table.
   - `MATCH 2` then `UNLOCK OK` → the same row, credited to whoever enrolled slot 2.
   - `NO MATCH` → logs a failed attempt. `UNSURE` is forwarded but never logged.
   - `TRY <slot> TAKEN 1` (with that slot's enrolment open on the dashboard) → Take 1 shows as recorded on the lock. The other words are `AGAIN`, `REDO`, `COMMON`, `AGREED` and `FAILED`, each followed by a try number 1-5. Never logged.
4. Click **Remote Unlock** on the React dashboard → Serial Monitor prints `[CMD -> STM32] OPEN` and ESP32 emits `OPEN\n` on `GPIO 17`.
5. Delete an enrolled user in the dashboard → `wand/retired` publishes the retired slot list and ESP32 emits `FORGET <slot>\n` for each slot.

## 6. Test Enrolment Upload & Rebuild Download Over HTTPS

### Upload (`REC ... END` → `PUT /api/device/enrolment-recordings/{slot}/{take}`)
1. Start an enrolment from a signed-in user session (`POST /api/enrolment`) and note the returned `slot`.
2. In Serial Monitor (or from STM32), send a valid bulk take:
   ```text
   REC <slot> 1 <rows>
   <rows CSV lines: ax,ay,az,gx,gy,gz,btn>
   END <8-lowercase-hex-zlib-crc32>
   ```
3. The ESP32 validates every row and CRC-32, prepends the `ax,ay,az,gx,gy,gz,btn` header, and uploads via `PUT /api/device/enrolment-recordings/<slot>/1`.
4. Only after the backend returns HTTP `200` does the ESP32 reply `REC OK <slot> 1`; any bad framing, CRC mismatch, 3 s timeout, TLS/auth failure, or non-200 response replies `REC FAIL <slot> 1`.

### Rebuild Download (`REBUILD` → `GET /api/device/enrolment-recordings` → `REC ... END`)
1. Type `REBUILD` in Serial Monitor (or send `REBUILD\n` from the STM32).
2. The ESP32 streams `GET /api/device/enrolment-recordings` one take at a time into its single-take RAM buffer, strips the CSV header, computes CRC-32, and emits `REC <slot> <take> <rows>`, the data rows, and `END <crc32>`.
3. MQTT commands (`OPEN`, `FORGET <slot>`) are only processed between takes (never mid-take between `REC` and `END`).
4. Type `REC OK <slot> <take>` within 10 s for each take (a timeout or `REC FAIL` retries up to twice). After the last take is acknowledged, ESP32 emits `REBUILD DONE` to the STM32 and publishes `REBUILD DONE` on `wand/events` (or emits `REBUILD FAIL` on any TLS, auth, stream, or retry failure, or a new `REBUILD` from the STM32 mid-run).

## 7. Check the Event Replay Queue & PC Unit Tests

`wand/events` publishes at QoS 0, so the sketch buffers events the broker will not take and resends them on reconnect, but only while they are under five seconds old ([ADR 0010](../../docs/adr/0010-wand-events-are-replayed-only-while-fresh.md)).

1. Turn the hotspot off, wait for `[MQTT] Connecting to ...` to start failing, then type `UNLOCK OK` → Serial Monitor prints `[USB] Queued for replay: UNLOCK OK`.
2. Turn it back on. If the ESP32 is publishing again **within five seconds of that line being typed**, Serial Monitor prints `[replay -> MQTT wand/events] UNLOCK OK (OK)` and the row appears in the dashboard's unlock log.
3. Otherwise it prints `[replay] Older than 5000 ms, dropped: UNLOCK OK` and no row appears. That loss is deliberate: the log stores the arrival time, so a late replay would be dated wrong.

The five seconds run from when the event was queued, not from when the hotspot returns, and a Wi-Fi reconnect plus the TLS handshake can use most of it. So expect step 3 for a Wi-Fi drop and step 2 for a broker that merely blinks; raise `EVENT_QUEUE_MAX_AGE_MS` in `esp32_bridge/event_queue.h` if the hardware says the window is too tight.

To run both PC unit tests from `firmware/esp32`:

```bash
gcc -Wall -Wextra -Iesp32_bridge test/test_event_queue.c -o test_event_queue.exe
./test_event_queue.exe

gcc -Wall -Wextra -Iesp32_bridge test/test_bulk_transfer.c -o test_bulk_transfer.exe
./test_bulk_transfer.exe
```
