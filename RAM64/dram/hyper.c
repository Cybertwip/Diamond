// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
// J36 Hyper Memory. CPU0 is the sole owner of the page table, codec and
// allocator. SMP lanes only receive contiguous, fully populated tiles.
#include "power.h"
#include "hyper.h"
#include "smp.h"
#include <string.h>

struct bank { uintptr_t start; uint32_t words; };
#include "pool_map.h"

#define PAGE_COUNT (HYPER_BYTES / (4 * CHUNK))
#define BUCKETS (1u << 18)
#define META_WORDS (6u << 18)
#define FIRST (HYPER_SCRATCH + META_WORDS)
#define SLOT 128u
#define PHYSICAL_SLOTS ((POOL_TOTAL_WORDS - FIRST) / SLOT)
#define SLOTS(n) (((n) + 4u + SLOT - 2u) / (SLOT - 1u))
// Keep room to stage a complete two-page update, even when the pool is full.
#define RESERVE (2u * SLOTS(CHUNK))
#define MAX_WORDS (1u << 20)
#define WIFI_SLOTS 1024u
#ifndef HYPER_TEST_SLOTS
#define LIMIT (PHYSICAL_SLOTS - RESERVE)
#else
#define LIMIT HYPER_TEST_SLOTS
#endif

struct store {
    uint32_t pages[PAGE_COUNT], index[BUCKETS];
    uint32_t used, frontier, free, mapped, unique, raw, refused;
    uint32_t page[CHUNK], compare[CHUNK], encoded[2 * CHUNK];
    uint16_t history[CHUNK];
    uint32_t active, last, peak, jobs, slices, small_jobs, hits;
    uint32_t undo[MAX_WORDS / CHUNK + 1];
    // Small tiles can run even with no contiguous free slots.
    float small[3 * CHUNK];
    struct { uint32_t id, length; } wifi[WIFI_SLOTS];
    uint32_t cursor, cached;
};

_Static_assert(BOARD == 1 && POOL_MIB == 24 && CHUNK == 4096, "wrong board");
_Static_assert(HYPER_BYTES / 4 <= UINT32_MAX && HYPER_BYTES % (4 * CHUNK) == 0, "logical range");
_Static_assert(sizeof(struct store) <= 4 * META_WORDS && FIRST < WORDS, "metadata overlaps payload");
_Static_assert(LIMIT + RESERVE <= PHYSICAL_SLOTS, "too many slots");

// Slot zero denotes an unmapped, all-zero page. The first slot has a
// directory header. Continuations need only NEXT. No pointer is stored on wire.
enum { NEXT, HASH, LINK, REFS, SIZE, DATA };

static uint32_t *slot(struct worker *w, uint32_t id) {
    uint32_t pos = (id - 1) * SLOT;
    if (pos < WORDS - FIRST) return (uint32_t *)(w->ram + FIRST + pos);
    pos -= WORDS - FIRST;
    for (unsigned i = 0; i < sizeof banks / sizeof banks[0]; i++) {
        if (pos < banks[i].words)
            return (uint32_t *)(uintptr_t)banks[i].start + pos;
        pos -= banks[i].words;
    }
    __builtin_unreachable(); // private allocator IDs are bounded by PHYSICAL_SLOTS
}

// Literal packets are [count, words...]. A back-reference is one word,
// [distance:16, count:16], with overlap allowed. Raw pages cost no extra
// codec words. The dictionary is reset per page so every page is seekable.
static unsigned encode(struct store *s) {
    memset(s->history, 0, sizeof s->history);
    unsigned n = 0, literals = 0;
    for (unsigned i = 0; i < CHUNK;) {
        unsigned h = (s->page[i] * 2654435761u) >> 20;
        unsigned prev = s->history[h];
        s->history[h] = i + 1;
        unsigned run = 0;
        if (prev) {
            prev--;
            while (i + run < CHUNK && s->page[prev + run] == s->page[i + run]) run++;
        }
        if (run >= 3) {
            s->encoded[n++] = ((i - prev) << 16) | run;
            literals = 0;
            i += run;
        } else {
            if (!literals) {
                s->encoded[n++] = 0;
                literals = n;
            }
            s->encoded[literals - 1]++;
            s->encoded[n++] = s->page[i++];
        }
        if (n >= CHUNK) return CHUNK;
    }
    return n;
}

static int decode(const uint32_t *in, unsigned size, uint32_t *page) {
    unsigned n = 0;
    for (unsigned i = 0; i < size;) {
        unsigned code = in[i++], run = code & 65535, dist = code >> 16;
        if (!run || run > CHUNK - n || dist > n) return 0;
        if (dist) {
            for (unsigned j = 0; j < run; j++) page[n+j] = page[n+j-dist];
        } else {
            if (run > size - i) return 0;
            memcpy(page + n, in + i, 4 * run);
            i += run;
        }
        n += run;
    }
    return n == CHUNK;
}

static uint32_t fingerprint(const uint32_t *page) {
    uint32_t hash = 2166136261u;
    for (unsigned i = 0; i < CHUNK; i++) hash = (hash ^ page[i]) * 16777619u;
    return hash ^ (hash >> 16);
}

static int unpack(struct worker *w, struct store *s, unsigned id, uint32_t *page) {
    if (!id) {
        memset(page, 0, 4 * CHUNK);
        return 1;
    }
    if (id > s->frontier) return 0;
    const uint32_t *head = slot(w, id);
    unsigned size = head[SIZE];
    if (!size || size > CHUNK || !head[REFS]) return 0;
    uint32_t *dst = size == CHUNK ? page : s->encoded;
    for (unsigned i = 0; i < size;) {
        if (!id || id > s->frontier) return 0;
        uint32_t *part = slot(w, id);
        unsigned start = i ? 1 : DATA;
        unsigned count = size-i < SLOT-start ? size-i : SLOT-start;
        memcpy(dst + i, part + start, 4 * count);
        id = part[NEXT];
        i += count;
    }
    return !id && (size == CHUNK || decode(dst, size, page)) && fingerprint(page) == head[HASH];
}

static void release(struct worker *w, struct store *s, uint32_t id) {
    if (!id) return;
    uint32_t *head = slot(w, id);
    if (--head[REFS]) return;
    uint32_t *link = &s->index[head[HASH] % BUCKETS];
    while (*link != id) link = &slot(w, *link)[LINK];
    *link = head[LINK];
    s->unique--;
    s->raw -= head[SIZE] == CHUNK;
    while (id) {
        uint32_t *part = slot(w, id);
        uint32_t next = part[NEXT];
        part[NEXT] = s->free;
        s->free = id;
        s->used--;
        id = next;
    }
}

static enum status retain(struct worker *w, struct store *s, uint32_t *result) {
    unsigned i = 0;
    while (i < CHUNK && !s->page[i]) i++;
    if (i == CHUNK) {
        *result = 0;
        return OK;
    }
    uint32_t hash = fingerprint(s->page);
    uint32_t *bucket = &s->index[hash % BUCKETS];
    for (unsigned id = *bucket; id;) {
        service_power(w);
        uint32_t *head = slot(w, id);
        if (hash == head[HASH]) {
            if (!unpack(w, s, id, s->compare)) return HYPER_CORRUPT;
            if (!memcmp(s->page, s->compare, 4 * CHUNK)) {
                head[REFS]++;
                *result = id;
                return OK;
            }
        }
        id = head[LINK];
    }
    unsigned size = encode(s);
    const uint32_t *src = size == CHUNK ? s->page : s->encoded;
    uint32_t *link = result;
    for (unsigned pos = 0; pos < size;) {
        unsigned id = s->free ? s->free : ++s->frontier;
        uint32_t *part = slot(w, id);
        if (s->free) s->free = part[NEXT];
        s->used++;
        *link = id;
        link = &part[NEXT];
        unsigned start = pos ? 1 : DATA;
        unsigned count = size-pos < SLOT-start ? size-pos : SLOT-start;
        memcpy(part + start, src + pos, 4 * count);
        pos += count;
    }
    *link = 0;
    uint32_t *head = slot(w, *result);
    head[HASH] = hash;
    head[LINK] = *bucket;
    head[REFS] = 1;
    head[SIZE] = size;
    *bucket = *result;
    s->unique++;
    s->raw += size == CHUNK;
    return OK;
}

// A SAVE spans at most two pages. Stage both immutable replacements before
// publishing either. Count old pages freed by this commit only once.
static enum status transfer_pages(struct worker *w, struct store *s, uint32_t pos,
                                  uint32_t *data, unsigned count, int write) {
    uint32_t first = pos / CHUNK, next[2];
    unsigned staged = 0;
    enum status status = OK;
    while (count) {
        unsigned off = pos % CHUNK, n = CHUNK - off;
        if (n > count) n = count;
        service_power(w);
        if ((!write || n != CHUNK) && !unpack(w, s, s->pages[pos/CHUNK], s->page)) {
            status = HYPER_CORRUPT;
            goto abort;
        }
        if (write) {
            memcpy(s->page + off, data, 4 * n);
            status = retain(w, s, &next[staged]);
            if (status != OK) goto abort;
            staged++;
        } else {
            memcpy(data, s->page + off, 4 * n);
        }
        count -= n;
        pos += n;
        data += n;
    }
    unsigned committed = s->used;
    for (unsigned i = 0; i < staged; i++) {
        uint32_t old = s->pages[first+i];
        if (!old || (i && old == s->pages[first])) continue;
        uint32_t *head = slot(w, old);
        unsigned drops = 1 + (staged == 2 && !i && old == s->pages[first+1]);
        if (head[REFS] == drops) committed -= SLOTS(head[SIZE]);
    }
    if (committed > LIMIT) {
        s->refused++;
        status = HYPER_FULL;
        goto abort;
    }
    for (unsigned i = 0; i < staged; i++) {
        uint32_t old = s->pages[first+i];
        s->pages[first+i] = next[i];
        s->mapped += (next[i] != 0) - (old != 0);
        release(w, s, old);
    }
    return OK;
abort:
    while (staged) release(w, s, next[--staged]);
    return status;
}

#include "solver.inc"

enum status hyper_dispatch(struct worker *w, unsigned *reply) {
    const struct header *h = &w->frame.h;
    // Diamond clears all 24 MiB before accepting a bulk or mailbox request.
    struct store *s = (struct store *)(w->ram + HYPER_SCRATCH);
    // USB storage commands are gated off while a LAN session owns the board.
    if (s->cached) hyper_wifi(w, NULL, NULL, NULL);
    if (h->op == HYPER_STATS) {
        const uint32_t stats[] = {
            0x31534d48u, s->active*4, s->last*4, s->peak*4,
            s->jobs, s->slices, s->small_jobs, s->hits
        };
        memcpy(w->frame.data, stats, sizeof stats);
        *reply = sizeof stats / 4;
        return OK;
    }
    if (h->op >= HYPER_MATH && h->op <= HYPER_MATH + GELU - MATMUL)
        return solve(w, s, h->op - HYPER_MATH + MATMUL);
    if (h->op == HYPER_INFO) {
        const uint32_t info[] = {
            0x31505948u, PAGE_COUNT, CHUNK * 4, POOL_TOTAL_WORDS * 4,
            HYPER_SCRATCH * 4, META_WORDS * 4, LIMIT * SLOT * 4, s->used * SLOT * 4,
            s->mapped, s->unique, s->raw, s->refused
        };
        memcpy(w->frame.data, info, sizeof info);
        *reply = sizeof info / 4;
        return OK;
    }
    if (h->op != SAVE && h->op != LOAD && h->op != HYPER_TRIM) return BAD_OP;
    // The 16x window fits in 32-bit word offsets, not 32-bit byte offsets.
    if (h->out || h->b > HYPER_BYTES / 4 || h->n > HYPER_BYTES / 4 - h->b) return BAD_RANGE;
    if (h->op == HYPER_TRIM) {
        if (h->b % CHUNK || h->n % CHUNK) return BAD_LENGTH;
        for (unsigned i = 0; i < h->n / CHUNK; i++) {
            if (!(i % 64)) service_power(w);
            uint32_t *entry = &s->pages[h->b / CHUNK + i];
            if (*entry) {
                release(w, s, *entry);
                s->mapped--;
                *entry = 0;
            }
        }
        return OK;
    }
    if (h->n > CHUNK) return BAD_LENGTH;
    if (h->a > HYPER_SCRATCH || h->n > HYPER_SCRATCH - h->a) return BAD_RANGE;
    return transfer_pages(w, s, h->b, (uint32_t *)(w->ram + h->a), h->n, h->op == SAVE);
}
