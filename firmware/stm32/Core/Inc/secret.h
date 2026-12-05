/* The secret-gesture lock (ADR 0006): ml/lock.py's enrol and read with the network backend, in C.
 *
 * No HAL calls, so test/test_secret.c runs it on a PC against what lock.py makes of the same recordings.
 * Every limit comes from secret_gesture_model.h, which ml/evaluate.py writes. */
#ifndef SECRET_H
#define SECRET_H

#include <stddef.h>
#include <stdint.h>

#include "imu.h"
#include "secret_gesture_model.h"

#define SECRET_TRIES 5           // enrolment tries per secret gesture, as lock.TRIES
#define SECRET_MAX_SAMPLES 600   // 6 s at 100 Hz, the longest recording ml/collect.py keeps
#define SECRET_NO_MATCH (-1)     // secret_read(): a failed attempt
#define SECRET_UNSURE (-2)       // junk, never a failed attempt (ADR 0002)

typedef struct
{
  int32_t slot;  // the dashboard's, never reused (ADR 0008)
  float description[SECRET_GESTURE_MODEL_DESCRIPTION_LENGTH];  // unit length
} secret_gesture_t;

typedef enum { SECRET_ENROLLED, SECRET_MISMATCHED_TRY, SECRET_COMMON_SHAPE } secret_enrol_t;

/* One recording's unit-length description, press to release, as lock.py's Network.prepare. Returns 0, or
 * SECRET_UNSURE for junk or if the network fails. Only the first SECRET_MAX_SAMPLES are used. */
int secret_describe(const imu_sample_t *samples, size_t n, float description[SECRET_GESTURE_MODEL_DESCRIPTION_LENGTH]);

/* A secret gesture from five tries' descriptions, as lock.py's Lock.enrol once no try is junk.
 * SECRET_ENROLLED fills secret; SECRET_MISMATCHED_TRY sets *try_number to the try to do again, 1-5. */
secret_enrol_t secret_enrol(const float tries[SECRET_TRIES][SECRET_GESTURE_MODEL_DESCRIPTION_LENGTH],
                            float secret[SECRET_GESTURE_MODEL_DESCRIPTION_LENGTH], int *try_number);

/* The slot of the nearest stored secret gesture if it is within the threshold, else SECRET_NO_MATCH,
 * or SECRET_UNSURE for junk, as lock.py's Lock.read. Nothing stored opens for nobody. */
int secret_read(const imu_sample_t *samples, size_t n, const secret_gesture_t *stored, size_t count);

/* The model in use, as the CRC-32 of the network's weights. The store is stamped with it, so a board
 * flashed with a new model rebuilds its secret gestures before it opens (ADR 0005). A change to how
 * recordings are prepared, with the same weights, is not a new model: retrain or erase the store. */
uint32_t secret_model(void);

#endif /* SECRET_H */
