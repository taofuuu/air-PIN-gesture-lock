# Repo structure

Three people, three parts. Each part builds and tests on its own and talks to the others
only through the interfaces at the bottom of this file. Change an interface only after
all three agree.

| Part | Owner |
|------|-------|
| ML gesture model | taofuuu |
| PIN mapping | 1999-Chin |
| ESP32 + web IoT dashboard | pedigree-pp |

## Layout

```
air-PIN-gesture-lock/
├── README.md                 overview, wiring, how to build and flash
├── STRUCTURE.md              this file
├── GLOSSARY.md               the words we use for the domain
├── CLAUDE.md                 where AI agents find the issue tracker and these docs
├── docker-compose.yml        local PostgreSQL and Mosquitto MQTT broker  ESP32
├── docs/adr/                 decisions that are hard to undo, and why
├── docs/agents/              issue tracker, triage labels and domain docs for AI agents
├── hardware/
│   ├── wand.scad             3D-printed wand handle
│   ├── stl/                  print-ready parts: wand_* from wand.scad, nucleo_* from CAD
│   ├── measurements/         photos of the module sizes the wand is fitted to
│   └── wiring.svg            how the sensor and button connect to the Nucleo
├── firmware/
│   ├── stm32/                STM32CubeIDE project, NUCLEO-F411RE          shared
│   │   ├── *.ioc             CubeMX pins and peripherals                 shared
│   │   ├── test/             PC unit tests (gesture, button, relay, link)
│   │   └── Core/
│   │       ├── AI/           network code generated from ml/model/       ML
│   │       ├── Inc/          one header per module = the interfaces below
│   │       └── Src/
│   │           ├── main.c    init, button, relay, calls the modules      shared
│   │           ├── imu.c     MPU-6050 driver                             shared
│   │           ├── button.c  KY-004: hold = gesture, double tap = clear  shared
│   │           ├── relay.c   KY-019: one timed unlock pulse, cooldown    shared
│   │           ├── gesture.c runs the trained model on a recording       ML
│   │           ├── pin.c     gesture sequence -> PIN check               PIN mapping
│   │           ├── link.c    UART messages to and from the ESP32         ESP32
│   │           └── tool_*.c  bench firmware, one per build configuration (tool.h)
│   └── esp32/                ESP32 UART <-> MQTT bridge                  ESP32
│       ├── esp32_bridge/     Arduino IDE sketch and config template      ESP32
│       └── test/             PC unit test (event replay queue)
├── backend/                  FastAPI API, WebSocket hub and PostgreSQL   ESP32
│   ├── app/                  routers, models, schemas, MQTT/WS services  ESP32
│   └── tests/                pytest suite (cd backend && pytest)         ESP32
├── frontend/                 React + Vite + Tailwind web dashboard       ESP32
├── infra/                    local dev config (Mosquitto MQTT broker)    ESP32
└── ml/                       training on the PC                          ML
    ├── collect.py            records labelled gestures from the Nucleo's USB serial
    ├── dataset.py            loads ml/data/ as raw recordings for training
    ├── test_pipeline.py      python -m unittest discover ml
    ├── requirements.txt      pip install -r ml/requirements.txt
    ├── train.py              trains, evaluates and exports the model
    ├── data/                 one folder per gesture, one CSV per recording;
    │                         folders starting with _ are for evaluation only
    └── model/                exported model that gesture.c is generated from
```

The model runs on the STM32 because the sensor is wired there. Code generated from
`ml/model/` (X-CUBE-AI) goes into `firmware/stm32/Core/AI/` and is
regenerated, never edited by hand.

## Interfaces

**1. IMU to ML** (`imu.h`)

```c
typedef struct { int16_t ax, ay, az, gx, gy, gz; } imu_sample_t;  // raw MPU-6050 counts
```

Sample rate and full-scale ranges are fixed in `imu.c`. Training data must be recorded with
the same settings, so changing them means re-recording.

**2. ML to PIN mapping** (`gesture.h`)

```c
typedef enum { GESTURE_UP, GESTURE_DOWN, GESTURE_LEFT, GESTURE_RIGHT, GESTURE_COUNT } gesture_t;
int gesture_classify(const imu_sample_t *samples, size_t n);  // gesture_t, or -1 if unsure
```

One button hold = one gesture: recording starts when the button is pressed and stops when it
is released. That saves the model from having to find where one gesture ends and the next begins.

A gesture ID is a plain int: PIN mapping and the dashboard store and compare it, and never assume
how many gestures there are or which ID is which. `-1` means unsure and every caller handles it.
These two rules let the model be swapped without touching the other parts
([ADR 0001](docs/adr/0001-classifier-first-embedding-later.md)).

**3. PIN mapping to main** (`pin.h`)

```c
typedef enum { PIN_INCOMPLETE, PIN_OK, PIN_WRONG } pin_result_t;
void pin_reset(void);
pin_result_t pin_add(int gesture);  // main energises the relay on PIN_OK
```

A `-1` from `gesture_classify()` is never stored in a PIN and never fills a slot; on entry it is
neither a digit nor a wrong digit, and the user is asked to repeat
([ADR 0002](docs/adr/0002-unsure-gestures-are-never-pin-input.md)).

**4. STM32 to ESP32** (`link.h`, UART 115200 8N1, one text line per message)

```
STM32 -> ESP32:  GESTURE <id>    UNLOCK OK    UNLOCK FAIL    (four-stroke lock)
                 MATCH <slot>    NO MATCH     UNSURE         (secret gestures)
ESP32 -> STM32:  OPEN            (remote unlock from the dashboard)
```

`GESTURE <id>` belongs to the four-stroke lock. Under secret gestures the lock reports
`MATCH <slot>`, `NO MATCH` or `UNSURE` instead: a no match is a failed attempt and an unsure is not,
so they stay separate lines. A slot is a small plain int that only the dashboard's database maps to a
user and that is never reused, and `UNLOCK OK` / `UNLOCK FAIL` still say nothing about who
([ADR 0008](docs/adr/0008-lock-reports-a-match-by-slot-number.md)). Both vocabularies coexist until
the four-stroke lock is removed.

Enrolment recordings cross this wire too, because the IMU is on the STM32 and Wi-Fi is on the ESP32,
but not as the lines above: a recording is kilobytes, and both ends read 64-byte lines and drop
unknown ones. They go in a bulk transfer with its own framing and an acknowledgement per recording,
as the seven-column CSV `ml/collect.py` already writes. The framing is not defined yet
([ADR 0009](docs/adr/0009-enrolment-recordings-travel-as-the-collect-csv.md)).

USART2 is the ST-LINK USB serial and stays free for `ml/collect.py` and debug prints, so the
ESP32 uses another UART. Both boards are 3.3 V logic; connect TX to RX, RX to TX and GND.

**5. ESP32 to backend** (MQTT; TLS on 8883 to the cloud broker, plain 1883 to the local broker in `docker-compose.yml`)

| Topic | Direction | Payload |
|-------|-----------|---------|
| `wand/events` | ESP32 → backend | The same text lines interface 4 defines, whichever lock is built |
| `wand/cmd` | backend → ESP32 | `OPEN` (remote unlock from the dashboard) |
| `wand/status` | ESP32 → backend | `online` or `offline` (retained; `offline` is the broker Last Will and Testament) |

`wand/cmd` and the `offline` last will are QoS 1. `wand/events` and the `online` status are QoS 0,
because PubSubClient on the ESP32 can only publish at QoS 0, so an event can be lost on a bad link
and the backend's QoS 1 subscription cannot change that. An event the publish refuses waits in a
short queue on the ESP32 and is resent when the broker returns, but only while it is a few seconds
old, so a brief blip is recovered and a longer outage still loses its events. The unlock log is
therefore a record of what reached the backend, not of what the door did
([ADR 0010](docs/adr/0010-wand-events-are-replayed-only-while-fresh.md)). Only `wand/status` is retained;
`wand/events` and `wand/cmd` must not be retained, or a stored `OPEN` would unlock the door on
every reconnect.

Enrolment recordings do not use MQTT at all. At QoS 0 a dropped recording would never be reported,
and PubSubClient's packet buffer would have to be raised well past its default to carry one, so
between the ESP32 and the backend they move over HTTPS instead. The ESP32 verifies the backend with
the root CA of the backend's host, which need not be the broker's
([ADR 0009](docs/adr/0009-enrolment-recordings-travel-as-the-collect-csv.md)).

## Working rules

- Work on a short branch from `main`, named after the change, and merge it through a pull
  request. Delete the branch once it is merged.
- Everything lives on `main`. Firmware for testing one part on its own is a `tool_*.c` file with
  its own build configuration (see `tool.h`), never a branch: Debug and Release build the lock,
  Collect feeds `ml/collect.py`, GestureTest times the model, HwTest opens the relay on a click.
- Edit only your own files. Shared files (`main.c`, `imu.c`, `*.ioc`, headers in `Inc/`)
  change in small PRs that the others review.
- In CubeMX-generated files, write code only between `/* USER CODE BEGIN */` and
  `/* USER CODE END */`; regenerating wipes everything else.
- Test without the others:
  - ML: train and evaluate on the PC from `ml/data/`.
  - Firmware logic: `firmware/*/test/*.c` run on a PC with gcc; the command is at the top
    of each file.
  - PIN mapping: feed `pin_add()` fake gesture ids.
  - Backend: `cd backend && pytest` runs the API, WebSocket, auth, and MQTT handler suite on a PC.
  - ESP32: type the line protocol into a USB-serial terminal instead of a real STM32.
