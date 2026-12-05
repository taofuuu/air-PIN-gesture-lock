/* secret.c on a PC, against what ml/lock.py makes of the same recordings (test/secret_fixture.h). The
 * network is faked: it checks it was handed lock.py's tip path and answers with the real network's
 * output for that recording. From firmware/stm32:
 *
 *   gcc -Wall -Itest/stub -ICore/Inc -ICore/AI Core/Src/secret.c Core/Src/take.c test/test_secret.c -lm -o test_secret.exe
 *   ./test_secret.exe
 */
#include <assert.h>
#include <math.h>
#include <stdio.h>
#include <string.h>

#include "network.h"
#include "secret.h"
#include "secret_fixture.h"
#include "take.h"

#define POINTS SECRET_GESTURE_MODEL_POINTS
#define LENGTH SECRET_GESTURE_MODEL_DESCRIPTION_LENGTH
#define PATH_TOLERANCE 1e-4f  // float on the board against double in lock.py, on a path of size 1
#define RECORDINGS (sizeof fixture_recordings / sizeof fixture_recordings[0])

ai_u64 s_network_weights_array_u64[4] = {1, 2, 3, 4};

static float input[2][POINTS];
static float output[LENGTH];
static int current;  // the fixture recording being described
static int runs;
static float worst_path_error;

ai_error ai_network_create_and_init(ai_handle *network, const ai_handle activations[], const ai_handle weights[])
{
  *network = input;
  return (ai_error){AI_ERROR_NONE, 0};
}

ai_buffer *ai_network_inputs_get(ai_handle network, uint16_t *n_buffer)
{
  static ai_buffer in = {input};
  return &in;
}

ai_buffer *ai_network_outputs_get(ai_handle network, uint16_t *n_buffer)
{
  static ai_buffer out = {output};
  return &out;
}

int32_t ai_network_run(ai_handle network, const ai_buffer *in, ai_buffer *out)
{
  runs++;
  assert(!fixture_recordings[current].junk);
  for (int axis = 0; axis < 2; axis++)
    for (int k = 0; k < POINTS; k++)
    {
      float error = fabsf(input[axis][k] - fixture_recordings[current].path[axis][k]);
      worst_path_error = error > worst_path_error ? error : worst_path_error;
    }
  memcpy(output, fixture_recordings[current].output, sizeof output);
  return 1;
}

/* A fixture recording's samples from press to release, read from its CSV as ml/dataset.py does. */
static size_t load(int recording, imu_sample_t samples[SECRET_MAX_SAMPLES])
{
  char path[256];
  snprintf(path, sizeof path, "../../%s", fixture_recordings[recording].csv);
  FILE *f = fopen(path, "r");
  assert(f != NULL);
  char line[128];
  assert(fgets(line, sizeof line, f) && strncmp(line, "ax,ay,az,gx,gy,gz,btn", 21) == 0);
  size_t n = 0;
  int ax, ay, az, gx, gy, gz, btn;
  while (fscanf(f, "%d,%d,%d,%d,%d,%d,%d", &ax, &ay, &az, &gx, &gy, &gz, &btn) == 7)
  {
    if (!btn)
      continue;  // lead-in, from before the press
    assert(n < SECRET_MAX_SAMPLES);
    int m = fixture_recordings[recording].mirror ? -1 : 1;
    samples[n++] = (imu_sample_t){ax, m * ay, az, m * gx, gy, m * gz};
  }
  fclose(f);
  return n;
}

static int describe(int recording, float description[LENGTH])
{
  static imu_sample_t samples[SECRET_MAX_SAMPLES];
  current = recording;
  return secret_describe(samples, load(recording, samples), description);
}

static void test_the_network_gets_lock_pys_tip_path_and_junk_never_reaches_it(void)
{
  for (size_t i = 0; i < RECORDINGS; i++)
  {
    float description[LENGTH];
    runs = 0;
    int answer = describe(i, description);
    assert(answer == (fixture_recordings[i].junk ? SECRET_UNSURE : 0));
    assert(runs == !fixture_recordings[i].junk);
  }
  printf("worst tip path point off by %g\n", worst_path_error);
  assert(worst_path_error < PATH_TOLERANCE);
}

static void test_a_description_is_the_network_output_scaled_to_unit_length(void)
{
  float description[LENGTH], length = 0, dot = 0;
  describe(0, description);
  for (int i = 0; i < LENGTH; i++)
  {
    length += description[i] * description[i];
    dot += description[i] * fixture_recordings[0].output[i];
  }
  assert(fabsf(length - 1) < 1e-5f && dot > 0);
}

static void test_enrol_answers_as_lock_py_does(void)
{
  for (size_t e = 0; e < sizeof fixture_enrolments / sizeof fixture_enrolments[0]; e++)
  {
    float tries[SECRET_TRIES][LENGTH], secret[LENGTH];
    for (int t = 0; t < SECRET_TRIES; t++)
      assert(describe(fixture_enrolments[e].tries[t], tries[t]) == 0);
    int try_number = 0;
    assert(secret_enrol(tries, secret, &try_number) == fixture_enrolments[e].answer);
    if (fixture_enrolments[e].answer == SECRET_MISMATCHED_TRY)
      assert(try_number == fixture_enrolments[e].try_number);
    if (e == 0)
      for (int i = 0; i < LENGTH; i++)
        assert(fabsf(secret[i] - fixture_secret[i]) < 1e-5f);
  }
}

static void test_read_answers_as_lock_py_does(void)
{
  secret_gesture_t stored[] = {{FIXTURE_SLOT + 1, {-1}}, {FIXTURE_SLOT, {0}}};  // a far one first
  memcpy(stored[1].description, fixture_secret, sizeof fixture_secret);
  static imu_sample_t samples[SECRET_MAX_SAMPLES];
  for (size_t r = 0; r < sizeof fixture_reads / sizeof fixture_reads[0]; r++)
  {
    current = fixture_reads[r].recording;
    assert(secret_read(samples, load(current, samples), stored, 2) == fixture_reads[r].answer);
  }
}

static void test_nothing_stored_opens_for_nobody(void)
{
  static imu_sample_t samples[SECRET_MAX_SAMPLES];
  current = fixture_reads[0].recording;  // opens with the enrolment stored
  assert(secret_read(samples, load(current, samples), NULL, 0) == SECRET_NO_MATCH);
}

static void test_nothing_recorded_is_unsure(void)
{
  float description[LENGTH];
  assert(secret_describe(NULL, 0, description) == SECRET_UNSURE);
}

static void test_the_model_is_its_weights(void)
{
  uint32_t model = secret_model();
  assert(model == take_crc32(0, s_network_weights_array_u64, sizeof s_network_weights_array_u64));
  assert(secret_model() == model);
  s_network_weights_array_u64[3] ^= 1u << 20;  // retrained: any weight changes
  assert(secret_model() != model);
  s_network_weights_array_u64[3] ^= 1u << 20;
}

int main(void)
{
  test_the_network_gets_lock_pys_tip_path_and_junk_never_reaches_it();
  test_a_description_is_the_network_output_scaled_to_unit_length();
  test_enrol_answers_as_lock_py_does();
  test_read_answers_as_lock_py_does();
  test_nothing_stored_opens_for_nobody();
  test_nothing_recorded_is_unsure();
  test_the_model_is_its_weights();
  puts("ok");
  return 0;
}
