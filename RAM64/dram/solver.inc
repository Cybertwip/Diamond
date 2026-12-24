// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
// Included by hyper.c so the page allocator stays private to CPU0.

// The allocator grows up from FIRST. Borrow the untouched end of the final
// bank for one command, leaving room for every replacement page in raw form
// and the two-page SAVE reserve. Free-list holes are consumed before frontier
// moves. No borrowed pointer survives the final SMP barrier.
static float *workspace(struct worker *w, struct store *s, unsigned *words, unsigned pages) {
    if (!s->used) s->free = s->frontier = 0;
    unsigned high = s->used + pages * SLOTS(CHUNK);
    if (high < s->frontier) high = s->frontier;
    unsigned room = high < LIMIT ? (LIMIT - high) * SLOT : 0;
    unsigned tail = banks[sizeof banks / sizeof banks[0] - 1].words;
    if (room > tail) room = tail;
    float *data;
    if (room < 3 * CHUNK) {
        room = 3 * CHUNK;
        data = s->small;
        s->small_jobs++;
    } else {
        unsigned need = *words < room ? *words : room;
        data = (float *)slot(w, LIMIT + RESERVE + 1 - (need + SLOT - 1) / SLOT);
    }
    if (*words > room) *words = room;
    s->active = s->last = *words;
    if (s->active > s->peak) s->peak = s->active;
    return data;
}

static void run_tile(struct worker *w, struct store *s, unsigned op, unsigned m, unsigned n,
                     unsigned k, const float *a, const float *b, float *out) {
    // A partially received USB frame may belong to an unrelated request.
    struct header saved = w->frame.h;
    w->frame.h.op = op;
    w->frame.h.m = m;
    w->frame.h.n = n;
    w->frame.h.k = k;
    smp_compute(w, &(struct tile){a, b, out, 0, m});
    w->frame.h = saved;
    s->slices++;
}

static enum status move_words(struct worker *w, struct store *s, unsigned pos, float *data,
                              unsigned size, int write) {
    while (size) {
        unsigned count = CHUNK - pos % CHUNK;
        if (count > size) count = size;
        enum status rc = transfer_pages(w, s, pos, (uint32_t *)data, count, write);
        if (rc != OK) return rc;
        data += count;
        pos += count;
        size -= count;
    }
    return OK;
}

static enum status calculate(struct worker *w, struct store *s, unsigned op,
                             float *buf, unsigned room) {
    const struct header *h = &w->frame.h;
    unsigned m = h->m, n = h->n, k = h->k, width = k ? k : n;
    // Keep the right matrix resident across row bands. Under pressure take
    // narrower column bands, never split a dot product or normalization row.
    unsigned cols = n;
    if (k && k*n + width + n > room) cols = (room - width) / (k + 1);
    for (unsigned col = 0; col < n; col += cols) {
        unsigned nc = n-col < cols ? n-col : cols;
        unsigned right = k * nc;
        float *a = buf + right;
        unsigned rows = (room - right) / (width + nc + (!k && op <= MUL ? nc : 0));
        enum status rc;
        if (k && nc == n) {
            rc = move_words(w, s, h->b, buf, right, 0);
            if (rc != OK) return rc;
        } else if (k) {
            for (unsigned i = 0; i < k; i++) {
                rc = move_words(w, s, h->b + i*n + col, buf + i*nc, nc, 0);
                if (rc != OK) return rc;
            }
        }
        for (unsigned row = 0; row < m; row += rows) {
            unsigned nr = m-row < rows ? m-row : rows;
            float *out = a + nr*width;
            float *b = k ? buf : NULL;
            rc = move_words(w, s, h->a + row*width, a, nr*width, 0);
            if (rc != OK) return rc;
            if (!k && op <= MUL) {
                b = out + nr*nc;
                rc = move_words(w, s, h->b + row*n, b, nr*nc, 0);
                if (rc != OK) return rc;
            }
            run_tile(w, s, op, nr, nc, k, a, b, out);
            if (nc == n) {
                rc = move_words(w, s, h->out + row*n, out, nr*n, 1);
                if (rc != OK) return rc;
            } else {
                for (unsigned i = 0; i < nr; i++) {
                    rc = move_words(w, s, h->out + (row+i)*n + col, out + i*nc, nc, 1);
                    if (rc != OK) return rc;
                }
            }
        }
    }
    return OK;
}

static int valid_range(unsigned pos, unsigned length) {
    return pos <= HYPER_BYTES/4 && length <= HYPER_BYTES/4 - pos;
}

static enum status solve(struct worker *w, struct store *s, unsigned op) {
    const struct header *h = &w->frame.h;
    unsigned m = h->m, n = h->n, k = h->k;
    if (!m || !n || n > CHUNK || k > CHUNK || (op == MATMUL) != (k != 0) ||
        (uint64_t)m*n > MAX_WORDS || (uint64_t)m*k > MAX_WORDS ||
        k*n > MAX_WORDS || (uint64_t)m*n*k > (1u << 24)) return BAD_SHAPE;
    unsigned out = m*n, a = k ? m*k : out, b = k ? k*n : op <= MUL ? out : 0;
    if (!valid_range(h->a, a) || !valid_range(h->b, b) || !valid_range(h->out, out))
        return BAD_RANGE;
    if ((h->a < h->out+out && h->out < h->a+a) ||
        (b && h->b < h->out+out && h->out < h->b+b)) return OVERLAP;

    // Pin output versions for rollback. Adjacent non-overlapping tensors may
    // share a physical page, including the first or last page of the result.
    unsigned first = h->out / CHUNK, pages = (h->out%CHUNK + out + CHUNK-1) / CHUNK;
    unsigned room = a + b + out;
    float *buf = workspace(w, s, &room, pages);
    for (unsigned i = 0; i < pages; i++) {
        unsigned id = s->undo[i] = s->pages[first+i];
        if (id) slot(w, id)[REFS]++;
    }
    enum status rc = calculate(w, s, op, buf, room);
    s->active = 0;
    for (unsigned i = 0; i < pages; i++) {
        service_power(w);
        unsigned id = s->undo[i];
        if (rc != OK) {
            unsigned current = s->pages[first+i];
            s->pages[first+i] = id;
            s->mapped += (id != 0) - (current != 0);
            id = current;
        }
        release(w, s, id);
    }
    if (rc == OK) {
        w->solved++;
        s->jobs++;
    }
    return rc;
}

// A separate, session-scoped directory for Wi-Fi. The peer can only refer
// to earlier tiles of this connection. No logical or physical offsets cross
// the network. Missing capacity is a cache miss, never a failed calculation.
static int remember(struct worker *w, struct store *s, const float *p, unsigned length) {
    unsigned i = s->cursor;
    s->cursor = (i + 1) % WIFI_SLOTS;
    release(w, s, s->wifi[i].id);
    s->wifi[i].id = s->wifi[i].length = 0;
    if (LIMIT - s->used < SLOTS(CHUNK)) return 0;
    // Finite operands can still overflow. Never admit such a result as a
    // reference that would bypass the panel's finite-input check.
    for (unsigned j = 0; j < length; j++)
        if (!__builtin_isfinite(p[j])) return 0;
    memcpy(s->page, p, 4*length);
    memset(s->page + length, 0, 4*(CHUNK-length));
    if (retain(w, s, &s->wifi[i].id) != OK) return 0;
    s->wifi[i].length = length;
    return 1;
}

static int fetch(struct worker *w, struct store *s, unsigned ref, unsigned length,
                 const float **src, float *dst) {
    if (!ref) {
        memcpy(dst, *src, 4*length);
        *src += length;
        return 1;
    }
    if (ref > WIFI_SLOTS || s->wifi[ref-1].length != length ||
        !unpack(w, s, s->wifi[ref-1].id, s->page)) return 0;
    memcpy(dst, s->page, 4*length);
    s->hits++;
    return 1;
}

// The panel has validated the inline frame size, shape and operation.
// Return bits 0..2 for successfully cached left, right and output, or 8
// to terminate an invalid session before sending any data.
unsigned hyper_wifi(void *worker, const uint32_t *h, const float *data, float *out) {
    struct worker *w = worker;
    struct store *s = (struct store *)(w->ram + HYPER_SCRATCH);
    if (!h) {
        if (s->cached) {
            for (unsigned i = 0; i < WIFI_SLOTS; i++) {
                if (!(i % 16)) service_power(w);
                release(w, s, s->wifi[i].id);
            }
            memset(s->wifi, 0, sizeof s->wifi);
            s->cursor = s->cached = 0;
        }
        return 0;
    }
    unsigned m = h[3] & 65535, n = h[4] & 65535, k = h[5];
    unsigned a = m*(k ? k : n), b = (k ? k : m)*n, c = m*n;
    unsigned size = a + b + c;
    float *p = workspace(w, s, &size, 3);
    if (!fetch(w, s, h[3] >> 16, a, &data, p) ||
        !fetch(w, s, h[4] >> 16, b, &data, p+a)) {
        s->active = 0;
        return 8;
    }
    run_tile(w, s, h[2], m, n, k, p, p+a, p+a+b);
    memcpy(out, p+a+b, 4*c);
    // workspace() reserved room for three raw pages while encoding.
    unsigned mask = 0;
    s->cached = 1;
    mask |= remember(w, s, p, a);
    mask |= remember(w, s, p+a, b) << 1;
    mask |= remember(w, s, p+a+b, c) << 2;
    s->active = 0;
    s->jobs++;
    w->solved++;
    return mask;
}
