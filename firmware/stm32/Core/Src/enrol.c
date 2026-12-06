#include "enrol.h"

#include <string.h>

#include "link.h"
#include "store.h"

void enrol_start(enrol_t *e, int32_t slot, uint32_t now_ms)
{
  if (e->state != ENROL_OFF && e->slot == slot)
    return;  // a slot is never reused, so this is the same ENROL delivered twice
  e->state = ENROL_RECORDING;
  e->slot = slot;
  e->started_ms = now_ms;
  e->next = 0;
  e->redo = 0;
  e->idle_n = 0;
}

void enrol_stop(enrol_t *e)
{
  if (e->state == ENROL_RECORDING)
    e->state = ENROL_OFF;
}

void enrol_idle_sample(enrol_t *e, const imu_sample_t *s)
{
  e->idle[e->idle_n++ % TAKE_LEAD_IN] = *s;
}

enrol_hold_t enrol_hold(enrol_t *e, const imu_sample_t *samples, size_t n)
{
  int t = e->next;
  // As ml/collect.py: the lead-in comes from just before this press, and the next starts afresh
  e->n_lead[t] = e->idle_n < TAKE_LEAD_IN ? e->idle_n : TAKE_LEAD_IN;
  for (size_t i = 0; i < e->n_lead[t]; i++)
    e->lead_in[t][i] = e->idle[(e->idle_n - e->n_lead[t] + i) % TAKE_LEAD_IN];
  e->idle_n = 0;

  if (n < ENROL_MIN_SAMPLES || n > SECRET_MAX_SAMPLES || secret_describe(samples, n, e->tries[t]) != 0)
    return ENROL_AGAIN;
  memcpy(e->samples[t], samples, n * sizeof *samples);
  e->n[t] = n;
  if (!e->redo && ++e->next < SECRET_TRIES)
    return ENROL_TAKEN;

  e->redo = 0;
  int try_number;
  switch (secret_enrol(e->tries, e->gesture.description, &try_number))
  {
  case SECRET_ENROLLED:
    e->state = ENROL_SENDING;
    take_tx_start(&e->tx, e->slot, 1);
    return ENROL_AGREED;
  case SECRET_MISMATCHED_TRY:
    e->next = try_number - 1;
    e->redo = 1;
    return ENROL_MISMATCHED;
  case SECRET_COMMON_SHAPE:
    break;
  }
  e->next = 0;
  return ENROL_COMMON_SHAPE;
}

void enrol_answer(enrol_t *e, int32_t slot, int take, int ok)
{
  if (e->state == ENROL_SENDING)
    take_tx_answer(&e->tx, slot, take, ok);
}

int enrol_poll(enrol_t *e, uint32_t (*now)(void))
{
  uint32_t now_ms = now();
  if (e->state == ENROL_RECORDING && now_ms - e->started_ms > ENROL_TIMEOUT_MS)
  {
    e->state = ENROL_OFF;
    return -1;
  }
  if (e->state != ENROL_SENDING)
    return 0;

  take_tx_state_t tx = take_tx_poll(&e->tx, now_ms);
  if (tx == TAKE_TX_STORED && e->tx.take < SECRET_TRIES)
  {
    take_tx_start(&e->tx, e->slot, e->tx.take + 1);
    tx = TAKE_TX_SEND;
  }
  int t = e->tx.take - 1;
  switch (tx)
  {
  case TAKE_TX_SEND:
    link_send_take(e->slot, e->tx.take, e->lead_in[t], e->n_lead[t], e->samples[t], e->n[t]);
    take_tx_sent(&e->tx, now());  // a six-second take takes 2 s to cross, and the 10 s start at END
    return 0;
  case TAKE_TX_STORED:
    e->state = ENROL_OFF;
    e->gesture.slot = e->slot;
    return store_add(&e->gesture) == 0 ? 1 : -1;
  case TAKE_TX_FAILED:
    e->state = ENROL_OFF;
    return -1;
  case TAKE_TX_IDLE:
  case TAKE_TX_WAITING:
    break;
  }
  return 0;
}
