/* ml/lock.py's secret-gesture lock with ml/network.py's backend, on the board.
 *
 * Core/AI is generated from ml/model/secret_gesture_model.onnx. is_junk(), gravity() and tip_path()
 * repeat the functions of the same name in ml/lock.py and must keep matching them, or the network sees
 * paths it wasn't trained on; test/test_secret.c checks they do. */
#include <math.h>
#include <stdio.h>
#include <string.h>

#include "network.h"
#include "network_data.h"
#include "secret.h"
#include "take.h"

#define POINTS SECRET_GESTURE_MODEL_POINTS
#define LENGTH SECRET_GESTURE_MODEL_DESCRIPTION_LENGTH
#define DEG_PER_COUNT SECRET_GESTURE_MODEL_DEG_PER_COUNT
#define RAD_PER_COUNT (DEG_PER_COUNT * 0.0174532925f)

AI_ALIGNED(4) static ai_u8 activations[AI_NETWORK_DATA_ACTIVATIONS_SIZE];
static ai_handle network = AI_HANDLE_NULL;

static int network_ready(void)
{
  if (network != AI_HANDLE_NULL)
    return 1;
  const ai_handle buffers[] = {activations};
  ai_error err = ai_network_create_and_init(&network, buffers, NULL);
  if (err.type == AI_ERROR_NONE)
    return 1;
  printf("secret: network init failed, type %d code %d\r\n", (int)err.type, (int)err.code);
  network = AI_HANDLE_NULL;
  return 0;
}

/* No gesture: the tip barely moved, or the wand mostly twisted. */
static int is_junk(const imu_sample_t *samples, size_t n)
{
  float travel = 0, twist = 0;
  for (size_t t = 0; t < n; t++)
  {
    float gy = samples[t].gy, gz = samples[t].gz;
    twist += fabsf((float)samples[t].gx);
    travel += sqrtf(gy * gy + gz * gz);
  }
  travel *= DEG_PER_COUNT;
  twist *= DEG_PER_COUNT;
  return travel < SECRET_GESTURE_MODEL_MIN_TRAVEL ||
         twist > SECRET_GESTURE_MODEL_MAX_TWIST_SHARE * (twist + travel);
}

/* Gravity's y and z in the wand at the press: the accelerometer over the whole press, each sample
 * turned back by the gyro to how the wand was held at the press. (w, x, y, z) is the turn since then. */
static void gravity(const imu_sample_t *samples, size_t n, float *up_y, float *up_z)
{
  float w = 1, x = 0, y = 0, z = 0, sum_y = 0, sum_z = 0;
  for (size_t t = 0; t < n; t++)
  {
    const imu_sample_t *r = &samples[t];
    float ax = r->ax, ay = r->ay, az = r->az;
    float tx = 2 * (y * az - z * ay), ty = 2 * (z * ax - x * az), tz = 2 * (x * ay - y * ax);
    sum_y += ay + w * ty + z * tx - x * tz;
    sum_z += az + w * tz + x * ty - y * tx;

    float rx = r->gx * RAD_PER_COUNT, ry = r->gy * RAD_PER_COUNT, rz = r->gz * RAD_PER_COUNT;
    float angle = sqrtf(rx * rx + ry * ry + rz * rz);
    if (angle > 0)
    {
      float c = cosf(angle / 2), s = sinf(angle / 2) / angle;
      float nw = w * c - (x * rx + y * ry + z * rz) * s, nx = x * c + (w * rx + y * rz - z * ry) * s,
            ny = y * c + (w * ry + z * rx - x * rz) * s, nz = z * c + (w * rz + x * ry - y * rx) * s;
      float norm = sqrtf(nw * nw + nx * nx + ny * ny + nz * nz);
      w = nw / norm, x = nx / norm, y = ny / norm, z = nz / norm;
    }
  }
  *up_y = sum_y;
  *up_z = sum_z;
}

/* How far the tip moved during one sample, (right, up), with twist undone by (c, s). */
static void step(const imu_sample_t *r, float c, float s, float *right, float *up, float *length)
{
  float gy = c * r->gy - s * r->gz, gz = s * r->gy + c * r->gz;
  *right = -gz;  // turning about -z moves the tip right and about -y up
  *up = -gy;
  *length = sqrtf(gz * gz + gy * gy);
}

/* The tip path as POINTS (right, up) points evenly spaced along it from (0, 0), its larger extent
 * scaled to 1: lock.tip_path then lock.resample, walking the path twice instead of storing it. */
static void tip_path(const imu_sample_t *samples, size_t n, float path[2][POINTS])
{
  float up_y, up_z;
  gravity(samples, n, &up_y, &up_z);
  float twist = atan2f(up_y, up_z), c = cosf(twist), s = sinf(twist);

  float total = 0, right, up, length;
  for (size_t t = 0; t < n; t++)
  {
    step(&samples[t], c, s, &right, &up, &length);
    total += length;
  }

  // Segment j runs from point (x, y), at along, to the next point; np.interp's choice of segment
  float x = 0, y = 0, along = 0, lo[2] = {0, 0}, hi[2] = {0, 0};
  size_t j = 0;
  step(&samples[0], c, s, &right, &up, &length);
  for (int k = 0; k < POINTS; k++)
  {
    float at = k == POINTS - 1 ? total : k * (total / (POINTS - 1));
    while (j + 1 < n && along + length <= at)
    {
      x += right, y += up, along += length;
      step(&samples[++j], c, s, &right, &up, &length);
    }
    float frac = length > 0 ? (at - along) / length : 0;
    path[0][k] = x + frac * right;
    path[1][k] = y + frac * up;
    for (int axis = 0; axis < 2; axis++)
    {
      lo[axis] = fminf(lo[axis], path[axis][k]);
      hi[axis] = fmaxf(hi[axis], path[axis][k]);
    }
  }

  float extent = fmaxf(hi[0] - lo[0], hi[1] - lo[1]);  // a tip that never moved stays at (0, 0)
  if (extent > 0)
    for (int k = 0; k < POINTS; k++)
      path[0][k] /= extent, path[1][k] /= extent;
}

static float dot(const float *a, const float *b)
{
  float sum = 0;
  for (int i = 0; i < LENGTH; i++)
    sum += a[i] * b[i];
  return sum;
}

static void unit(float *v)
{
  float norm = sqrtf(dot(v, v));
  if (norm > 0)
    for (int i = 0; i < LENGTH; i++)
      v[i] /= norm;
}

/* The tries' descriptions but skip averaged and scaled to unit length, as Network.combine. */
static void combine(const float tries[SECRET_TRIES][LENGTH], int skip, float out[LENGTH])
{
  memset(out, 0, LENGTH * sizeof(float));
  for (int t = 0; t < SECRET_TRIES; t++)
    for (int i = 0; t != skip && i < LENGTH; i++)
      out[i] += tries[t][i];
  unit(out);
}

int secret_describe(const imu_sample_t *samples, size_t n, float description[LENGTH])
{
  if (n > SECRET_MAX_SAMPLES)
    n = SECRET_MAX_SAMPLES;
  if (n == 0 || is_junk(samples, n) || !network_ready())
    return SECRET_UNSURE;
  // The input and output buffers live inside activations, so inference overwrites the input
  ai_buffer *in = ai_network_inputs_get(network, NULL), *out = ai_network_outputs_get(network, NULL);
  tip_path(samples, n, in[0].data);
  if (ai_network_run(network, in, out) != 1)
    return SECRET_UNSURE;
  memcpy(description, out[0].data, LENGTH * sizeof(float));
  unit(description);
  return 0;
}

secret_enrol_t secret_enrol(const float tries[SECRET_TRIES][LENGTH], float secret[LENGTH], int *try_number)
{
  // Each try against the other four; one bad try pulls the others' distances up too, but less
  float apart[SECRET_TRIES], others[LENGTH];
  int worst = 0;
  for (int t = 0; t < SECRET_TRIES; t++)
  {
    combine(tries, t, others);
    apart[t] = 1 - dot(tries[t], others);
    if (apart[t] > apart[worst])
      worst = t;
  }
  if (apart[worst] > SECRET_GESTURE_MODEL_CONSISTENCY_LIMIT)  // INFINITY switches it off
  {
    *try_number = worst + 1;
    return SECRET_MISMATCHED_TRY;
  }

  float combined[LENGTH];
  combine(tries, -1, combined);
  for (int s = 0; s < SECRET_GESTURE_MODEL_COMMON_SHAPES; s++)
    if (1 - dot(secret_gesture_model_common_shapes[s], combined) <= SECRET_GESTURE_MODEL_COMMON_SHAPE_LIMIT)  // -INFINITY switches it off
      return SECRET_COMMON_SHAPE;
  memcpy(secret, combined, sizeof combined);
  return SECRET_ENROLLED;
}

int secret_read(const imu_sample_t *samples, size_t n, const secret_gesture_t *stored, size_t count)
{
  float performed[LENGTH];
  if (secret_describe(samples, n, performed) != 0)
    return SECRET_UNSURE;
  size_t nearest = 0;
  float nearest_apart = INFINITY;
  for (size_t i = 0; i < count; i++)
  {
    float apart = 1 - dot(performed, stored[i].description);
    if (apart < nearest_apart)
      nearest = i, nearest_apart = apart;
  }
  return nearest_apart <= SECRET_GESTURE_MODEL_THRESHOLD ? stored[nearest].slot : SECRET_NO_MATCH;
}

uint32_t secret_model(void)
{
  return take_crc32(0, s_network_weights_array_u64, sizeof s_network_weights_array_u64);
}
