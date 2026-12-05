# Air PIN Gesture Lock

Embedded systems lab project: a door lock you open by drawing your secret gesture in the air.
Each user enrols one secret gesture of their own. Hold the button, draw the gesture with the
MPU-6050 wand, and if it matches any enrolled user's secret gesture the relay energizes the solenoid
and the lock opens.

## Hardware

| Part | Role |
|------|------|
| STM32 Nucleo-F411RE | Main controller |
| MPU-6050 (I2C) | Accelerometer/gyro that captures the gestures |
| KY-004 push button | Held for exactly the length of one gesture |
| KY-019 5V relay module | Switches the solenoid supply |
| 5V solenoid lock | The lock itself |
| ESP32 (UART) | Wi-Fi and the web IoT dashboard |

## Wiring

Pins are fixed in the CubeMX `.ioc`; keep this table in sync with it.
[hardware/wiring.svg](hardware/wiring.svg) draws the sensor and button wiring.

| Part | Pin | Nucleo pin |
|------|-----|------------|
| MPU-6050 | SDA / SCL | D14 (PB9) / D15 (PB8), I2C1 |
| MPU-6050 | VCC / GND | 3V3 / GND |
| KY-004 | S | D4 (PB5), GPIO input with pull-up, low while pressed |
| KY-004 | + (middle pin) / - | 3V3 / GND |
| KY-019 | S | D7 (PA8), GPIO output, high = relay on |
| KY-019 | + / - | 5V / GND |
| ESP32 | RX / TX / GND | D8 (PA9, USART1_TX) / D2 (PA10, USART1_RX) / GND |

> Power the solenoid from its own 5V supply through the relay's COM/NO contacts, not from the
> Nucleo's 5V pin, and put a flyback diode across the solenoid. Share GND with the Nucleo.

## Project layout

See [STRUCTURE.md](STRUCTURE.md) for the folders, who owns which part, and the interfaces
between the parts.

The STM32CubeIDE project lives in `firmware/stm32/`. Open it with
*File → Import → General → Existing Projects into Workspace* and pick `firmware/stm32` in this
repo, leaving *Copy projects into workspace* unticked.
Build output and machine-local IDE files are ignored by `.gitignore`.

## Build and flash

The one project builds several firmwares. Pick one from the arrow next to the hammer
(*Project → Build Configurations → Set Active*), build (Ctrl+B), then *Run → Debug* to flash over
the on-board ST-LINK.

| Build configuration | Firmware |
|---------------------|----------|
| Debug, Release | the lock: a secret gesture stored in flash opens it for 3 s, and each hold is reported as `MATCH <slot>`, `NO MATCH` or `UNSURE` |
| Collect | streams samples and the button for `ml/collect.py` |
| GestureTest | enrols secret gestures from five holds, then reads each hold: prints the answer and how long it took, and a match opens the relay. Commands on the ST-LINK serial port are listed in `tool_gesture_test.c` |
| HwTest | no model: a button click opens the relay for 3 s, and the gyro and button are printed |

Each configuration builds into its own folder (`Debug/`, `Collect/`, ...), so the debug launch
must point at that folder's `.elf`.

## Web dashboard

The FastAPI backend (`backend/`) and React frontend (`frontend/`) run alongside PostgreSQL (or
Supabase) and an MQTT broker (`docker-compose.yml`).

> **Upgrade note (web password split):** Signing in uses a typed web password (min 8 chars) stored
> in `users.password_hash`. Accounts created before this change stored gesture hashes and cannot
> sign in — wipe the `users` table (or run `docker compose down -v` for local Postgres) and
> re-register accounts when deploying this update.

> **Upgrade note (wand PIN removed):** The four-stroke wand PIN is gone, and with it the
> `user_lock_pins` table, which the backend no longer reads or creates. A database that already has
> it keeps it until you drop it; nothing else references it, so this is safe at any time:
>
> ```sql
> DROP TABLE IF EXISTS user_lock_pins;
> ```
