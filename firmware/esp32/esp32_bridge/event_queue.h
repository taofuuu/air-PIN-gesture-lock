/*
 * Replay buffer for wand/events lines the MQTT publish would not take (STRUCTURE.md interface 5,
 * ADR 0010). Pure C with no Arduino headers, so test/test_event_queue.c can exercise it on a PC.
 */
#ifndef EVENT_QUEUE_H
#define EVENT_QUEUE_H

#include <stddef.h>
#include <stdint.h>
#include <string.h>

#define EVENT_QUEUE_CAPACITY 8
#define EVENT_QUEUE_LINE_SIZE 64

/* Replay an event only while it is this young. A later replay is worse than the loss:
 * unlock_logs.created_at is the arrival time, so a stale UNLOCK would be logged at the wrong
 * moment, and a stale GESTURE would land in whatever capture had started since (ADR 0010). */
#define EVENT_QUEUE_MAX_AGE_MS 5000U

/* After a publish is refused, wait this long before trying again. publish() can return false
 * while connected() is still true, and loop() would otherwise retry thousands of times a second
 * until the event expired. Well under the age window, so a waiting event still gets several tries. */
#define EVENT_QUEUE_RETRY_BACKOFF_MS 500U

typedef struct
{
  char line[EVENT_QUEUE_LINE_SIZE];
  /* uint32_t, not unsigned long, so the rollover below happens on a PC exactly as on the ESP32 */
  uint32_t queued_at_ms;
} EventQueueEntry;

typedef struct
{
  EventQueueEntry entries[EVENT_QUEUE_CAPACITY];
  size_t head;
  size_t count;
  int backing_off;
  uint32_t failed_at_ms;
} EventQueue;

static inline void event_queue_init(EventQueue *q)
{
  q->head = 0;
  q->count = 0;
  q->backing_off = 0;
  q->failed_at_ms = 0;
}

static inline size_t event_queue_count(const EventQueue *q)
{
  return q->count;
}

/* Append a line, oldest first out. Returns 1 if a full buffer had to lose its oldest event. */
static inline int event_queue_push(EventQueue *q, const char *line, uint32_t now_ms)
{
  int dropped_oldest = 0;
  if (q->count == EVENT_QUEUE_CAPACITY)
  {
    q->head = (q->head + 1) % EVENT_QUEUE_CAPACITY;
    q->count--;
    dropped_oldest = 1;
  }

  EventQueueEntry *slot = &q->entries[(q->head + q->count) % EVENT_QUEUE_CAPACITY];
  size_t len = strlen(line);
  if (len >= EVENT_QUEUE_LINE_SIZE)
  {
    len = EVENT_QUEUE_LINE_SIZE - 1;
  }
  memcpy(slot->line, line, len);
  slot->line[len] = '\0';
  slot->queued_at_ms = now_ms;
  q->count++;
  return dropped_oldest;
}

/* The oldest queued line, or NULL when nothing is waiting. */
static inline const char *event_queue_peek(const EventQueue *q)
{
  return q->count == 0 ? NULL : q->entries[q->head].line;
}

/* 1 when the oldest queued event is too old to replay, 0 when it is fresh or nothing is queued. */
static inline int event_queue_front_expired(const EventQueue *q, uint32_t now_ms)
{
  if (q->count == 0)
  {
    return 0;
  }
  /* Unsigned subtraction, so a millis() rollover still measures the real elapsed time */
  return (now_ms - q->entries[q->head].queued_at_ms) > EVENT_QUEUE_MAX_AGE_MS;
}

/* Record a refused publish, so the next attempt waits out EVENT_QUEUE_RETRY_BACKOFF_MS. */
static inline void event_queue_note_failure(EventQueue *q, uint32_t now_ms)
{
  q->backing_off = 1;
  q->failed_at_ms = now_ms;
}

/* 1 when a publish may be tried now, 0 while still backing off from a refused one. The backoff
 * ends itself once it has run, so a later millis() rollover cannot make it bite again. */
static inline int event_queue_retry_due(EventQueue *q, uint32_t now_ms)
{
  if (!q->backing_off)
  {
    return 1;
  }
  if ((now_ms - q->failed_at_ms) < EVENT_QUEUE_RETRY_BACKOFF_MS)
  {
    return 0;
  }
  q->backing_off = 0;
  return 1;
}

static inline void event_queue_pop(EventQueue *q)
{
  if (q->count == 0)
  {
    return;
  }
  q->head = (q->head + 1) % EVENT_QUEUE_CAPACITY;
  q->count--;
}

#endif /* EVENT_QUEUE_H */
