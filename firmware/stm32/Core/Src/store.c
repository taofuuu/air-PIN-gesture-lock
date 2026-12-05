/* Secret gestures in the last flash sector, one record each, written once and never rewritten.
 *
 * Flash only clears bits until the sector is erased, so a record is added in a free (all ones) spot and
 * erased by clearing its erased word. Its slot is written last: a record cut short by a power loss is
 * neither free nor held, and is skipped. When the sector has no free spot left, what is held is copied
 * to RAM, the sector erased and written back.
 *
 * The sector's first record is the stamp instead: the model version that described everything held
 * (ADR 0005). It is written after everything it vouches for, so a rebuild or compaction cut short
 * leaves the sector unstamped, and the lock rebuilds again rather than trust a partial table. */
#include <stddef.h>
#include <string.h>

#include "store.h"

#define SECTOR_SIZE 0x20000u  // sector 7, 128 KB

typedef struct
{
  uint32_t erased;  // all ones until store_erase() clears it
  secret_gesture_t gesture;
} record_t;

#define RECORDS (SECTOR_SIZE / sizeof(record_t))
#define WORDS (sizeof(record_t) / sizeof(uint32_t))
#define FIRST 1  // records[0] holds the stamp

typedef struct
{
  uint32_t magic;  // STAMP_MAGIC once stamped: written last, so a stamp cut short is no stamp
  uint32_t model;
} stamp_t;

#define STAMP_MAGIC 0x504d5453u  // "STMP"; firmware before the stamp kept a record here instead

#ifdef USE_HAL_DRIVER
#include "stm32f4xx_hal.h"

static record_t *const records = (record_t *)0x08060000u;

static void unlock(void)
{
  HAL_FLASH_Unlock();
  __HAL_FLASH_CLEAR_FLAG(FLASH_FLAG_EOP | FLASH_FLAG_OPERR | FLASH_FLAG_WRPERR | FLASH_FLAG_PGAERR |
                         FLASH_FLAG_PGPERR | FLASH_FLAG_PGSERR);
}

static int erase_sector(void)
{
  FLASH_EraseInitTypeDef erase = {.TypeErase = FLASH_TYPEERASE_SECTORS, .Sector = FLASH_SECTOR_7,
                                  .NbSectors = 1, .VoltageRange = FLASH_VOLTAGE_RANGE_3};
  uint32_t bad_sector;
  unlock();
  HAL_StatusTypeDef status = HAL_FLASHEx_Erase(&erase, &bad_sector);
  HAL_FLASH_Lock();
  return status == HAL_OK ? 0 : -1;
}

static int write_word(uint32_t *at, uint32_t word)
{
  unlock();
  HAL_StatusTypeDef status = HAL_FLASH_Program(FLASH_TYPEPROGRAM_WORD, (uint32_t)at, word);
  HAL_FLASH_Lock();
  // The HAL flushes the data cache after an erase but not after programming
  __HAL_FLASH_DATA_CACHE_DISABLE();
  __HAL_FLASH_DATA_CACHE_RESET();
  __HAL_FLASH_DATA_CACHE_ENABLE();
  return status == HAL_OK ? 0 : -1;
}
#else
static uint32_t sector[SECTOR_SIZE / sizeof(uint32_t)];
static record_t *const records = (record_t *)sector;

static int erase_sector(void)
{
  memset(sector, 0xff, sizeof sector);
  return 0;
}

static int write_word(uint32_t *at, uint32_t word)
{
  *at &= word;  // like flash, only clears bits
  return 0;
}
#endif

static int is_free(const record_t *r)
{
  const uint32_t *words = (const uint32_t *)r;
  for (size_t i = 0; i < WORDS; i++)
    if (words[i] != 0xffffffffu)
      return 0;
  return 1;
}

static int is_held(const record_t *r)
{
  if (r->erased != 0xffffffffu || r->gesture.slot < 0)
    return 0;
  // Only a unit-length description is one store_add() wrote: leftover or half-erased bytes could match anything
  float sum = 0;
  for (size_t i = 0; i < SECRET_GESTURE_MODEL_DESCRIPTION_LENGTH; i++)
    sum += r->gesture.description[i] * r->gesture.description[i];
  return sum > 0.999f && sum < 1.001f;  // false for NaN and infinity too
}

static int write_record(record_t *r, const secret_gesture_t *gesture)
{
  uint32_t words[WORDS];
  memcpy(words, &(record_t){0, *gesture}, sizeof words);
  const size_t slot = offsetof(record_t, gesture.slot) / sizeof(uint32_t);
  for (size_t i = offsetof(record_t, gesture.description) / sizeof(uint32_t); i < WORDS; i++)
    if (write_word((uint32_t *)r + i, words[i]) != 0)
      return -1;
  return write_word((uint32_t *)r + slot, words[slot]);  // the slot last
}

static stamp_t *stamp(void)
{
  return (stamp_t *)&records[0];
}

static record_t *free_record(void)
{
  for (size_t i = FIRST; i < RECORDS; i++)
    if (is_free(&records[i]))
      return &records[i];
  return NULL;
}

/* A power loss between the erase and the last write back loses the gestures not yet written, and the
 * stamp with them, so the lock rebuilds them from the dashboard at the next start (ADR 0005). Upgrade to
 * two sectors taking turns if a rebuild ever can't. */
static secret_gesture_t loaded[STORE_MAX_SLOTS];  // store_add()'s and compact()'s, off the stack

static int compact(void)
{
  stamp_t kept = *stamp();
  size_t n = store_load(loaded);
  if (erase_sector() != 0)
    return -1;
  for (size_t i = 0; i < n; i++)
    if (write_record(&records[FIRST + i], &loaded[i]) != 0)
      return -1;
  return kept.magic == STAMP_MAGIC ? store_stamp(kept.model) : 0;
}

int store_add(const secret_gesture_t *gesture)
{
  if (!is_held(&(record_t){0xffffffffu, *gesture}))  // a negative slot, or a description store_load() would skip
    return -1;
  size_t held = store_load(loaded);
  int replacing = 0;
  for (size_t i = 0; i < held; i++)
    replacing |= loaded[i].slot == gesture->slot;
  if (!replacing && held >= STORE_MAX_SLOTS)
    return -1;

  record_t *added = free_record();
  if (added == NULL && (compact() != 0 || (added = free_record()) == NULL))
    return -1;
  if (write_record(added, gesture) != 0)
    return -1;
  // Only now the old one goes, so a power loss in between leaves the slot held
  for (size_t i = FIRST; i < RECORDS; i++)
    if (&records[i] != added && is_held(&records[i]) && records[i].gesture.slot == gesture->slot &&
        write_word(&records[i].erased, 0) != 0)
      return -1;
  return 0;
}

int store_erase(int32_t slot)
{
  for (size_t i = FIRST; i < RECORDS; i++)
    if (is_held(&records[i]) && records[i].gesture.slot == slot && write_word(&records[i].erased, 0) != 0)
      return -1;
  return 0;
}

int store_erase_all(void)
{
  return erase_sector();
}

size_t store_load(secret_gesture_t out[STORE_MAX_SLOTS])
{
  size_t n = 0;
  for (size_t i = FIRST; i < RECORDS; i++)
    if (is_held(&records[i]))
    {
      // A replace cut short leaves a slot held twice: the later record, the new one, wins
      size_t j = 0;
      while (j < n && out[j].slot != records[i].gesture.slot)
        j++;
      if (j < STORE_MAX_SLOTS)
      {
        out[j] = records[i].gesture;
        n += j == n;
      }
    }
  return n;
}

int store_stamp(uint32_t model)
{
  stamp_t *s = stamp();
  if (s->magic == STAMP_MAGIC && s->model == model)
    return 0;
  if (s->magic != 0xffffffffu || s->model != 0xffffffffu)
    return -1;  // flash can't rewrite a stamp: only an erase clears it
  if (write_word(&s->model, model) != 0)
    return -1;
  return write_word(&s->magic, STAMP_MAGIC);
}

int store_is_stamped(uint32_t model)
{
  return stamp()->magic == STAMP_MAGIC && stamp()->model == model;
}

int store_is_empty(void)
{
  for (size_t i = 0; i < RECORDS; i++)
    if (!is_free(&records[i]))
      return 0;
  return 1;
}
