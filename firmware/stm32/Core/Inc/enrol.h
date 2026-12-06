/* Enrolling a new user's secret gesture from the dashboard (ADR 0009, STRUCTURE.md interface 4).
 *
 * ENROL <slot> starts it, and each hold is then one try, checked the way the board enrols anyone: a junk
 * try, or one too short or too long for ml/collect.py, is done again; a try unlike the others is done
 * again; a gesture too close to a common shape starts over. Only once the five agree are they sent to
 * the ESP32 as takes 1-5, each after the last one's REC OK, so the database only ever holds takes the
 * lock enrolled from. Once the fifth is stored there, the gesture is stored in its slot.
 *
 * No HAL calls, so test/test_enrol.c runs it on a PC. main.c feeds it samples, holds and REC answers. */
#ifndef ENROL_H
#define ENROL_H

#include <stddef.h>
#include <stdint.h>

#include "imu.h"
#include "secret.h"
#include "take.h"

#define ENROL_MIN_SAMPLES 30       // 0.3 s, the shortest take ml/collect.py and the backend keep
// The backend's 300 s reservation, less a minute for the takes to cross before it lapses and they're refused.
// shortcut: a copy of enrolment_ttl_seconds, so changing that setting needs this too; send it in ENROL if it varies.
#define ENROL_TIMEOUT_MS 240000u

typedef enum
{
  ENROL_OFF,
  ENROL_RECORDING,  // each hold is a try
  ENROL_SENDING,    // the five agree and are crossing to the ESP32
} enrol_state_t;

typedef enum
{
  ENROL_TAKEN,         // kept: .next is the try the next hold fills
  ENROL_AGAIN,         // junk, too short or too long: the same try again
  ENROL_MISMATCHED,    // try .next + 1 is unlike the others: do it again
  ENROL_COMMON_SHAPE,  // too close to a common shape: start over with another gesture
  ENROL_AGREED,        // the five agree: they are being sent
} enrol_hold_t;

typedef struct
{
  enrol_state_t state;
  int32_t slot;
  uint32_t started_ms;
  int next;  // the try the next hold fills, 0-4
  int redo;  // the next hold does one try again, so the five are checked right after it
  imu_sample_t idle[TAKE_LEAD_IN];  // the last samples before the press, a ring
  size_t idle_n;                    // put in it since the last hold
  imu_sample_t lead_in[SECRET_TRIES][TAKE_LEAD_IN];
  size_t n_lead[SECRET_TRIES];
  imu_sample_t samples[SECRET_TRIES][SECRET_MAX_SAMPLES];
  size_t n[SECRET_TRIES];
  float tries[SECRET_TRIES][SECRET_GESTURE_MODEL_DESCRIPTION_LENGTH];
  secret_gesture_t gesture;
  take_tx_t tx;
} enrol_t;

/* ENROL <slot>: starts over, whatever was under way, unless it is the slot already enrolling. */
void enrol_start(enrol_t *e, int32_t slot, uint32_t now_ms);

/* ENROL STOP ends recording. Once the takes are crossing it is ignored: the backend refuses them. */
void enrol_stop(enrol_t *e);

/* A sample taken while the button is up: the last TAKE_LEAD_IN before a press are its take's lead-in. */
void enrol_idle_sample(enrol_t *e, const imu_sample_t *s);

/* One hold while recording. n counts every sample of the hold, even past the SECRET_MAX_SAMPLES kept. */
enrol_hold_t enrol_hold(enrol_t *e, const imu_sample_t *samples, size_t n);

/* REC OK / REC FAIL from the ESP32. */
void enrol_answer(enrol_t *e, int32_t slot, int take, int ok);

/* Sends the next take when it is due and resends a missed one. Call it often, with HAL_GetTick. Returns 1
 * once the gesture is stored, -1 if a take failed, flash failed or recording timed out, else 0. */
int enrol_poll(enrol_t *e, uint32_t (*now)(void));

#endif /* ENROL_H */
