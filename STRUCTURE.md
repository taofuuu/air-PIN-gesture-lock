# Repo structure

Three people, three parts. Each part builds and tests on its own and talks to the others
only through the interfaces at the bottom of this file. Change an interface only after
all three agree.

| Part | Owner |
|------|-------|
| ML gesture model | taofuuu |
| STM32 lock firmware | 1999-Chin |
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
│   │   ├── test/             PC unit tests (secret, store, button, relay, link, take, rebuild, enrol)
│   │   └── Core/
│   │       ├── AI/           network code generated from ml/model/       ML
│   │       ├── Inc/          one header per module = the interfaces below
│   │       └── Src/
│   │           ├── main.c    init, button, relay, calls the modules      STM32
│   │           ├── imu.c     MPU-6050 driver                             STM32
│   │           ├── button.c  KY-004: hold = gesture                     STM32
│   │           ├── relay.c   KY-019: one timed unlock pulse, cooldown    STM32
│   │           ├── secret.c  ml/lock.py's enrol and read, with the network ML
│   │           ├── store.c   secret gestures in flash, one per slot      ML
│   │           ├── rebuild.c secret gestures again from the database's takes  STM32
│   │           ├── enrol.c   a new user's five tries, then their takes   STM32
│   │           ├── link.c    UART messages to and from the ESP32         ESP32
│   │           ├── take.c    one enrolment take's framing, both ways     STM32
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
    ├── lock.py               model of the secret-gesture lock: enrol and read, with DTW or the network
    ├── network.py            the network that describes secret gestures and its training, behind the same lock
    ├── evaluate.py           rounds holding out one person each: trains the network, tunes both backends'
    │                         limits and reports them side by side against the ship targets, then
    │                         trains the final network on every recording and saves it to model/
    ├── test_pipeline.py      python -m unittest discover ml
    ├── test_lock.py          the lock model's tests, on made-up recordings
    ├── test_evaluate.py      nothing held out in a round reaches its training part; the saved header
    ├── requirements.txt      pip install -r ml/requirements.txt
    ├── data/                 one folder per gesture, one CSV per recording;
    │                         folders starting with _ are for evaluation only
    └── model/                secret_gesture_model.*, the exported network that Core/AI is generated
                              from, with the lock's limits and common shapes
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

**2. ML to main** (`secret.h`)

```c
int secret_describe(const imu_sample_t *samples, size_t n, float description[32]);  // 0, or SECRET_UNSURE
secret_enrol_t secret_enrol(const float tries[5][32], float secret[32], int *try_number);
int secret_read(const imu_sample_t *samples, size_t n, const secret_gesture_t *stored, size_t count);
uint32_t secret_model(void);  // CRC-32 of the network's weights
```

One button hold = one gesture: recording starts when the button is pressed and stops when it
is released, and only its first 6 s are kept. That saves the model from having to find where one
gesture ends and the next begins.

`secret_read()` gives the slot of the secret gesture that matched, `SECRET_NO_MATCH` or
`SECRET_UNSURE`, and main reports it on interface 4. A slot is a plain int that only the dashboard
maps to a user ([ADR 0008](docs/adr/0008-lock-reports-a-match-by-slot-number.md)). Unsure is never a
failed attempt and every caller handles it
([ADR 0006](docs/adr/0006-one-secret-gesture-per-user.md)). These are `ml/lock.py`'s enrol
and read with the network backend, and `test/test_secret.c` checks they answer as it does.

**3. Store to main** (`store.h`)

```c
int store_add(const secret_gesture_t *gesture);  // replaces any its slot had
int store_erase(int32_t slot);                   // FORGET <slot>
int store_erase_all(void);                       // before a rebuild
size_t store_load(secret_gesture_t out[STORE_MAX_SLOTS]);
int store_stamp(uint32_t model);                 // once a rebuild has stored everyone
int store_is_stamped(uint32_t model);
int store_is_empty(void);
```

Up to 16 secret gestures, one per slot, in the last flash sector, so they survive a power cycle.
With none stored, the lock opens for nobody but a remote `OPEN`.

The sector also carries a stamp: the `secret_model()` that described what it holds, written last.
At boot the lock opens by gesture only if the stamp matches the model it was flashed with. A new
model, a sector from before stamps, an erase, or a rebuild cut short by a reset all leave it unstamped,
and the lock rebuilds (interface 4). The GestureTest bench build stamps after each enrolment, so what
it enrols survives into the lock build. A change to how recordings are prepared that keeps the same
weights is not a new model: retrain, or erase the sector.

**4. STM32 to ESP32** (`link.h`, UART 115200 8N1, one text line per message)

```
STM32 -> ESP32:  MATCH <slot>    NO MATCH     UNSURE
                 UNLOCK OK       UNLOCK FAIL
                 REBUILD         (send me every enrolled user's takes)
                 TRY <slot> TAKEN|AGAIN|REDO|COMMON|AGREED|FAILED <1-5>    (how an enrolment went)
ESP32 -> STM32:  OPEN            (remote unlock from the dashboard)
                 FORGET <slot>   (that slot's user was deleted)
                 REBUILD DONE    (every take was sent and answered REC OK)
                 REBUILD FAIL    (the download or a take failed: nothing more is coming)
                 ENROL <slot>    (record a new secret gesture for that slot and send its five takes)
                 ENROL STOP      (the dashboard cancelled the enrolment)
Either way:      REC <slot> <take> <rows> ... END <crc32>    REC OK / REC FAIL   (one enrolment take)
```

Each hold is reported as `MATCH <slot>`, `NO MATCH` or `UNSURE`: a no match is a failed attempt and
an unsure is not, so they stay separate lines. A slot is a small plain int that only the dashboard's
database maps to a user and that is never reused, and `UNLOCK OK` / `UNLOCK FAIL` still say nothing
about who ([ADR 0008](docs/adr/0008-lock-reports-a-match-by-slot-number.md)).

After a `MATCH <slot>` the lock tries the relay and sends `UNLOCK OK` or `UNLOCK FAIL`. `NO MATCH` and
`UNSURE` are not followed by an unlock line. Since `wand/events` can lose any line (interface 5), the
backend pairs the lines like this:

- **Pairing.** An `UNLOCK OK` or `UNLOCK FAIL` is logged with the matched slot's user when it is the
  very next line after a `MATCH` and arrives at most 5 s after it. That matches ADR 0010's replay
  window, so an unlock replayed a few seconds behind a delivered match still pairs; one replayed at the
  very end of that window can arrive just too late. A retired or unknown slot names no user.
- **A `MATCH` with no unlock after it** logs nothing. A lost unlock line cannot be told apart from a
  relay that never answered. Any other line in between (`NO MATCH`, `UNSURE`, another `MATCH`, or a
  line the backend cannot read), the 5 s passing, or the backend sending `OPEN` ends the pending match. So the `UNLOCK OK`
  a remote open causes is never credited to an earlier match.
- **An `UNLOCK OK` or `UNLOCK FAIL` with no match before it** is logged with no user, as before. It is
  a remote `OPEN`, or an unlock whose `MATCH` line was lost.
- **`NO MATCH`** is logged as `UNLOCK_FAIL` with no user, because it is a failed attempt. **`UNSURE`**
  is never logged, because it is not an attempt (ADR 0006). The log therefore shows a no match
  and a refused relay alike.

`FORGET <slot>` makes the lock erase that slot's secret gesture from flash; a slot it does not hold is
ignored, so the ESP32 can send the whole retired list again on every reconnect
([ADR 0012](docs/adr/0012-the-lock-forgets-a-deleted-user-from-a-retained-list.md)).

Enrolment recordings cross this wire too, because the IMU is on the STM32 and Wi-Fi is on the ESP32.
One take crosses as a bulk transfer, STM32 to ESP32 during enrolment and ESP32 to STM32 during a
rebuild, with the same framing both ways
([ADR 0009](docs/adr/0009-enrolment-recordings-travel-as-the-collect-csv.md)):

```
sender:    REC <slot> <take> <rows>
           <rows> lines, each one row ax,ay,az,gx,gy,gz,btn
           END <crc32>
receiver:  REC OK <slot> <take>    or    REC FAIL <slot> <take>
```

- **Rows.** Each row is one data row of the seven-column CSV `ml/collect.py` writes, without the
  column header: the lead-in rows (`btn` 0), then the gesture rows (`btn` 1). The longest possible
  row, `-32768,` six times and then `1`, is 43 characters, so every line of a transfer fits the
  64-byte line buffers both ends already have and the take is read row by row.
- **Header.** `<take>` counts from 1 within one enrolment. A receiver refuses a header whose `<rows>`
  is more than the recording length limit allows, before any row arrives, so a bad count can never
  overrun its buffer.
- **Check.** `<crc32>` is the CRC-32 zlib computes (`zlib.crc32` in Python), as 8 lowercase hex
  digits, over each row's text followed by one `\n`, whatever line ending was actually sent.
- **Answer.** The receiver answers `REC OK` only when exactly `<rows>` rows arrived, each has seven
  integers in int16 range with `btn` 0 or 1, and the CRC matches. Anything else gets `REC FAIL` and
  the take is thrown away: a wrong count, a bad row, a CRC mismatch, a new `REC` before `END`, or no
  `END` within 3 s of the previous line. During enrolment the ESP32 answers only once the backend
  has stored the take too, so the STM32 hears one answer covering both hops. A corrupted take is
  never stored.
- **Retry.** The sender treats no answer within 10 s of `END` as `REC FAIL`, resends a failed take up
  to twice and then reports the failure. It starts the next take only after `REC OK`, which is the
  flow control. A take that arrives again under the same slot and take number replaces the earlier
  copy, so a resend after a lost `REC OK` does no harm.
- **Other lines.** While a take is crossing in one direction, that direction carries nothing else
  until `END`; the other direction is unaffected, because the UART is full duplex. In practice only an
  `OPEN` or `FORGET` during a rebuild ever waits, for one take, under 2 s. No `MATCH` or `UNLOCK` is
  produced during a transfer: the wand is reserved while someone enrols, and the lock opens for nobody
  while it rebuilds ([ADR 0005](docs/adr/0005-enrolment-recordings-in-the-hosted-database.md)).
- **Buffers.** Receiving, the STM32 keeps a take's gesture rows in the buffer a hold is recorded into,
  about 7 KB for a six-second take, and checks the lead-in rows without keeping them. Enrolling, it
  keeps all five tries whole, about 37 KB, until they agree and are sent. The ESP32 holds one whole take, never a user's five, between the wire and HTTPS,
  so a slow request never stalls the wire mid-take.

**Rebuild** ([ADR 0005](docs/adr/0005-enrolment-recordings-in-the-hosted-database.md)). When the
store is unstamped at boot (interface 3), the STM32 erases the sector, sends `REBUILD` and opens for
nobody by gesture until it finishes; a remote `OPEN` and `FORGET` still work. The ESP32 downloads every
enrolled user's takes and sends them one take at a time, each user's five together, then `REBUILD DONE`.
The STM32 describes each take as it arrives and enrols a user once their fifth is in, the way the board
enrols anyone. A user it cannot enrol under this model (a take now junk, tries that no longer agree, or
takes missing) is skipped and the rest are stored: they must enrol again. After `REBUILD DONE` it stamps
the sector and opens again. After `REBUILD FAIL`, a flash failure, or 30 s with no take after `REBUILD`
(the ESP32 may have been off), it erases and asks again, after 60 s for a failure.

**Enrolment** ([ADR 0009](docs/adr/0009-enrolment-recordings-travel-as-the-collect-csv.md)). When
the dashboard opens an enrolment, the backend publishes `ENROL <slot>` on `wand/cmd` and the ESP32
passes it on; if the publish fails, the enrolment is refused and the wand released. The STM32 then
takes each hold as one try, the way the GestureTest bench enrols: a junk try, or one outside
`ml/collect.py`'s 0.3-6 s, is done again, a try unlike the others is done again, and a gesture too
close to a common shape starts over, all told on the debug serial and, as `TRY` lines, to the
dashboard (below). Each try keeps up to five
lead-in rows from just before its press, as `ml/collect.py` does. Only once the five agree does it
send them, as takes 1-5 under that slot, so the database only ever holds takes the lock enrolled
from; it stores the gesture once the fifth is answered `REC OK`. When the dashboard releases an
enrolment, the backend publishes `ENROL STOP`, which ends recording; takes already crossing go on,
and the backend refuses them. The STM32 also gives up recording 240 s after `ENROL`, a minute inside
the backend's 300 s reservation so the takes can cross before it lapses, since a reservation that runs
out sends nothing. An `ENROL` is ignored while the lock is rebuilding or already holds
`STORE_MAX_SLOTS` gestures, because a user's old slot is retired as soon as the fifth take is stored;
the same `ENROL` delivered twice changes nothing.

**Enrolment progress.** Nothing is uploaded until the five tries agree, so the dashboard would hear
nothing until then. After each hold the STM32 sends `TRY <slot> <word> <n>`, with `n` the try the word is
about, 1-5:

| Line | Means |
|------|-------|
| `TRY <slot> TAKEN n` | try `n` was kept (1-4; the fifth is judged at once, so it gets one of the lines below) |
| `TRY <slot> AGAIN n` | that hold was junk, too short or too long: do try `n` again |
| `TRY <slot> REDO n` | all five were held and try `n` is unlike the others: do it again |
| `TRY <slot> COMMON 1` | too close to a common shape: start over from try 1 |
| `TRY <slot> AGREED 5` | the five agree and are about to be sent as takes |
| `TRY <slot> FAILED 5` | the enrolment ended with nothing stored: a take refused for good, 240 s of silence, or a flash failure |

It goes out before the first `REC` of the takes, so it never lands inside one. The ESP32 forwards it on
`wand/events` after checking its shape, like any other line. The backend ignores one whose slot is not the
enrolment holding the wand (a replayed or late line), keeps the five tries' states on that enrolment,
and sends `enrolment_try` over the WebSocket to the enrolling user alone, never to an admin or anyone
else. `GET /api/enrolment/details` carries them as `tries` and `try_result`, apart from `takes`, which
still means what the database holds. A try line is advisory: like any `wand/events` line it can be lost,
and the uploads remain the record of what was enrolled. It is never logged.

USART2 is the ST-LINK USB serial and stays free for `ml/collect.py` and debug prints, so the
ESP32 uses another UART. Both boards are 3.3 V logic; connect TX to RX, RX to TX and GND.

**5. ESP32 to backend** (MQTT; TLS on 8883 to the cloud broker, plain 1883 to the local broker in `docker-compose.yml`)

| Topic | Direction | Payload |
|-------|-----------|---------|
| `wand/events` | ESP32 → backend | The same STM32 → ESP32 text lines interface 4 defines |
| `wand/cmd` | backend → ESP32 | `OPEN` (remote unlock from the dashboard), `ENROL <slot>`, `ENROL STOP` (interface 4) |
| `wand/status` | ESP32 → backend | `online` or `offline` (retained; `offline` is the broker Last Will and Testament) |
| `wand/retired` | backend → ESP32 | Every retired slot, separated by spaces, such as `4 9 12` (retained); the ESP32 sends `FORGET <slot>` for each |

`wand/cmd`, `wand/retired` and the `offline` last will are QoS 1. `wand/events` and the `online` status are QoS 0,
because PubSubClient on the ESP32 can only publish at QoS 0, so an event can be lost on a bad link
and the backend's QoS 1 subscription cannot change that. An event the publish refuses waits in a
short queue on the ESP32 and is resent when the broker returns, but only while it is a few seconds
old, so a brief blip is recovered and a longer outage still loses its events. The unlock log is
therefore a record of what reached the backend, not of what the door did
([ADR 0010](docs/adr/0010-wand-events-are-replayed-only-while-fresh.md)). Only `wand/status` and
`wand/retired` are retained; `wand/events` and `wand/cmd` must not be retained, or a stored `OPEN`
would unlock the door on every reconnect. `wand/retired` is retained so that a lock that was offline
when a user was deleted forgets them as soon as it reconnects
([ADR 0012](docs/adr/0012-the-lock-forgets-a-deleted-user-from-a-retained-list.md)).

Enrolment recordings do not use MQTT at all. At QoS 0 a dropped recording would never be reported,
and PubSubClient's packet buffer would have to be raised well past its default to carry one, so
between the ESP32 and the backend they move over HTTPS instead. The ESP32 verifies the backend with
the root CA of the backend's host, which need not be the broker's
([ADR 0009](docs/adr/0009-enrolment-recordings-travel-as-the-collect-csv.md)), and signs in with its
own device token, never a user session
([ADR 0011](docs/adr/0011-the-lock-holds-one-random-device-token.md)).

## Working rules

- Work on a short branch from `main`, named after the change, and merge it through a pull
  request. Delete the branch once it is merged.
- Everything lives on `main`. Firmware for testing one part on its own is a `tool_*.c` file with
  its own build configuration (see `tool.h`), never a branch: Debug and Release build the lock,
  Collect feeds `ml/collect.py`, GestureTest enrols and reads secret gestures, HwTest opens the
  relay on a click.
- Edit only your own files. Shared files (`*.ioc`, headers in `Inc/`) change in small PRs that
  the others review.
- In CubeMX-generated files, write code only between `/* USER CODE BEGIN */` and
  `/* USER CODE END */`; regenerating wipes everything else.
- Test without the others:
  - ML: train and evaluate on the PC from `ml/data/`.
  - Firmware logic: `firmware/*/test/*.c` run on a PC with gcc; the command is at the top
    of each file.
  - Backend: `cd backend && pytest` runs the API, WebSocket, auth, and MQTT handler suite on a PC.
  - ESP32: type the line protocol into a USB-serial terminal instead of a real STM32.
