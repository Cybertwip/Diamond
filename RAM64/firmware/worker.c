// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
#include "worker.h"
#include "pool.h"
#ifdef RAM64_SMP
#include "smp.h"
#endif

// IEEE CRC-32, same convention as Python zlib.crc32. No tables in writable RAM.
static uint32_t checksum(struct frame *f) {
    uint32_t crc = ~0u;
    f->h.crc = 0;
    const uint8_t *p = (const uint8_t *)f;
    for (unsigned i = 0; i < sizeof(f->h) + 4 * f->h.count; ++i) {
        crc ^= p[i];
        for (unsigned j = 0; j < 8; ++j)
            crc = (crc >> 1) ^ (0xedb88320u & (0u - (crc & 1u)));
    }
    return ~crc;
}

void configure(struct worker *w, const struct resources *r) {
    w->words = WORDS;
    w->resources = r;
    w->storage = 0;
#ifdef RAM64_HYPER
    if (w->initialized) w->storage = HYPER_BYTES;
#endif
#if !__STDC_HOSTED__
    // Only a resident loader with an authoritative memory map can enlarge
    // this span. Never probe for RAM by touching an unknown address.
    if (r && r->ram_words >= WORDS &&
        r->ram_words <= (UINTPTR_MAX - (uintptr_t)w->ram) / sizeof(float))
        w->words = r->ram_words;
#if BOARD == 1 && defined(USB_DEVICE)
    if (w->charger_active && !r) {
        w->cleared = 0;
        j36_clear_next(w);
        return;
    }
#endif
    volatile float *pool = w->ram;
    for (uint32_t i = 0; i < w->words; ++i) {
        if (!(i & 16383)) service_power(w);
        pool[i] = 0;
    }
#endif
    if (r && r->available && r->reserve && r->io) {
        uint64_t bytes = r->available() & ~4095ull;
        if (bytes && !r->reserve(bytes)) w->storage = bytes;
    }
}

static int fits(const struct worker *w, uint32_t offset, uint32_t count) {
    return offset <= capacity(w) && count <= capacity(w) - offset;
}

// Only needed for nonpositive arguments. Range reduction keeps the polynomial
// on [-ln 2,0]. Clipping tiny terms avoids subnormal dependencies on ARM.
static float negexp(float x) {
    if (x < -80.f) return 0.f;
    if (!(x < 0.f)) return x == x ? 1.f : x;
    int e = (int)(-x * 1.44269504089f);
    float r = (x + e * 0.693145751953125f) + e * 0.00000142860682f;
    union { uint32_t u; float f; } scale = { (uint32_t)(127 - e) << 23 };
    float p = 1.f / 5040.f;
    p = 1.f / 720.f + r*p;
    p = 1.f / 120.f + r*p;
    p = 1.f / 24.f + r*p;
    p = 1.f / 6.f + r*p;
    return scale.f * (1.f + r * (1.f + r * (0.5f + r*p)));
}

static float sigmoid(float x) {
    float z = negexp(x > 0.f ? -x : x);
    return x >= 0.f ? 1.f / (1.f + z) : z / (1.f + z);
}

static void normalize(unsigned op, const float *x, float *y, unsigned n) {
    float sum = 0.f;
    if (op == SOFTMAX) {
        float peak = x[0];
        for (unsigned i = 1; i < n; ++i) if (x[i] > peak) peak = x[i];
        for (unsigned i = 0; i < n; ++i) sum += (y[i] = negexp(x[i] - peak));
    } else {
        float mean = 0.f;
        if (op == LAYERNORM) {
            for (unsigned i = 0; i < n; ++i) mean += x[i];
            mean /= n;
        }
        for (unsigned i = 0; i < n; ++i) {
            y[i] = x[i] - mean;
            sum += y[i] * y[i];
        }
        sum = __builtin_sqrtf(sum / n + 1.e-5f);
    }
    float inv = 1.f / sum;
    for (unsigned i = 0; i < n; ++i) y[i] *= inv;
}

// Only a tensor that straddles a physical gap needs a row buffer.
static inline const float *input_row(struct worker *w, const float *base, unsigned offset,
                                     unsigned i, unsigned width, float *scratch) {
    if (base) return base+i*width;
    pool_transfer(w, offset+i*width, scratch, width, GET);
    return scratch;
}

enum status compute_job(struct worker *w) {
    const struct header *h = &w->frame.h;
    unsigned m = h->m, n = h->n, k = h->k, op = h->op;
    if (op < MATMUL || op > GELU) return BAD_OP;
    if (!m || !n || m > DIM || n > DIM || k > DIM ||
        (op == MATMUL ? (!k || m*n*k > (1u<<24)) : k != 0)) return BAD_SHAPE;
    unsigned sa = op == MATMUL ? m*k : m*n;
    unsigned sb = op == MATMUL ? k*n : (op == ADD || op == MUL ? m*n : 0);
    if (!fits(w,h->a, sa) || !fits(w,h->b, sb) || !fits(w,h->out, m*n)) return BAD_RANGE;
    if ((h->out < h->a + sa && h->a < h->out + m*n) ||
        (sb && h->out < h->b + sb && h->b < h->out + m*n)) return OVERLAP;

    const float *left = direct(w,h->a,sa);
    const float *right = sb ? direct(w,h->b,sb) : NULL;
    float *output = direct(w,h->out,m*n);
#ifdef RAM64_SMP
    smp_compute(w, &(struct tile){left,right,output,0,m});
    w->solved++;
    return OK;
}

void compute_rows(struct worker *w, const struct tile *tile, unsigned cpu) {
    const struct header *h = &w->frame.h;
    unsigned n = h->n, k = h->k, op = h->op;
    int sb = op == ADD || op == MUL;
    const float *left = tile->a, *right = tile->b;
    float *output = tile->out;
#endif
    float left_row[DIM], right_row[DIM], result_row[DIM];
#ifdef RAM64_SMP
    for (unsigned i = tile->first; i < tile->end; ++i) {
        if (!cpu) service_power(w);
#else
    for (unsigned i = 0; i < m; ++i) {
        service_power(w);
#endif
        const float *a = input_row(w,left,h->a,i,k ? k : n,left_row);
        float *restrict c = output ? output+i*n : result_row;
        if (op == MATMUL) {
            for (unsigned j = 0; j < n; ++j) c[j] = 0.f;
            for (unsigned p = 0; p < k; ++p) {
                const float *b = input_row(w,right,h->b,p,n,right_row);
                float v = a[p];
                for (unsigned j = 0; j < n; ++j) c[j] += v * b[j];
            }
        } else if (op == SOFTMAX || op == RMSNORM || op == LAYERNORM) {
            normalize(op, a, c, n);
        } else {
            const float *b = sb ? input_row(w,right,h->b,i,n,right_row) : NULL;
            for (unsigned j = 0; j < n; ++j) {
                float x = a[j];
                switch (op) {
                case ADD:  c[j] = x + b[j]; break;
                case MUL:  c[j] = x * b[j]; break;
                case RELU: c[j] = x > 0.f ? x : 0.f; break;
                case SILU: c[j] = x * sigmoid(x); break;
                default:   c[j] = x * sigmoid(1.59576912f * (x + .044715f*x*x*x));
                }
            }
        }
        if (!output) pool_transfer(w,h->out+i*n,c,n,PUT);
    }
#ifndef RAM64_SMP
    w->solved++;
    return OK;
#endif
}

static enum status dispatch(struct worker *w, unsigned *reply) {
    struct frame *f = &w->frame;
    struct header *h = &f->h;
    if (h->count > CHUNK) return BAD_LENGTH;
    uint32_t expected = h->crc;
    if (h->magic != MAGIC || checksum(f) != expected) return BAD_CRC;
    if (h->count && h->op != PUT) return BAD_LENGTH;
#ifdef RAM64_HYPER
    if (w->initialized && h->op >= SAVE)
        return hyper_dispatch(w, reply);
#endif
    switch (h->op) {
    case HELLO: {
        uint64_t bytes = w->storage;
        uint8_t *out = (uint8_t *)f->data;
        for (unsigned i=0;i<sizeof bytes;i++) {
            out[i] = (uint8_t)bytes;
            bytes >>= 8;
        }
        *reply = 2;
#ifdef RAM64_SMP
        // CPU2 adds startup and completion masks. Keep CPU1 byte-compatible.
        if (h->k == 0x31555043u || h->k == 0x32555043u) {
            out[8] = w->cores;
            out[9] = out[10] = out[11] = 0;
            *reply = 3;
#ifdef RAM64_POWER_STATS
            const uint32_t stats[] = {w->power_checks,w->power_errors,w->power_skipped,w->power_restored};
            for (unsigned i=0; i<4; ++i)
                for (unsigned j=0; j<4; ++j) out[12+4*i+j] = stats[i] >> (8*j);
            *reply = 7;
#endif
            if (h->k == 0x32555043u) {
                for (unsigned i=4*(*reply); i<28; ++i) out[i] = 0;
                out[28] = w->smp_error;
                out[29] = w->smp_released;
                out[30] = w->smp_signalled;
                out[31] = w->smp_online;
                for (unsigned j=0; j<4; ++j)
                    out[32+j] = w->smp_detail >> (8*j);
                out[36] = w->smp_last;
                out[37] = out[38] = out[39] = 0;
                *reply = 10;
#ifdef RAM64_POWER_STATS
                // PWR1 is opt-in. Ordinary CPU2 clients expect exactly
                // ten words, including a full 32-bit completion mask.
                if (h->a == 0x31525750u) {
                    for (unsigned j=0; j<4; ++j)
                        out[40+j] = w->power_no_input >> (8*j);
                    *reply = 11;
                }
#endif
            }
        }
#endif
        return OK;
    }
    case SAVE:
    case LOAD: {
        uint64_t offset = ((uint64_t)h->out << 32) | h->b;
        if (!w->storage) return DISK_IO;
        if (!fits(w,h->a, h->n) || offset > w->storage/4 ||
            h->n > w->storage/4 - offset) return BAD_RANGE;
        return w->resources->io(h->op == SAVE, offset*4, w->ram+h->a, h->n*4) ? DISK_IO : OK;
    }
    case PUT:
        if (!fits(w,h->a, h->count)) return BAD_RANGE;
        pool_transfer(w,h->a,f->data,h->count,PUT);
        return OK;
    case GET:
        if (h->n > CHUNK) return BAD_LENGTH;
        if (!fits(w,h->a, h->n)) return BAD_RANGE;
        pool_transfer(w,h->a,f->data,h->n,GET);
        *reply = h->n;
        return OK;
    case ZERO:
        if (!fits(w,h->a, h->n)) return BAD_RANGE;
        pool_transfer(w,h->a,NULL,h->n,ZERO);
        return OK;
    default: return compute_job(w);
    }
}

void execute(struct worker *w) {
    struct header *h = &w->frame.h;
    unsigned reply = 0;
    enum status result = dispatch(w, &reply);
    h->magic = MAGIC;
    h->a = result;
    h->b = capacity(w);
    h->out = BOARD;
    h->m = w->solved;
    h->n = CHUNK;
    h->k = DIM;
    h->count = reply;
    h->crc = checksum(&w->frame);
}

void ready(struct worker *w) {
    struct header *h = &w->frame.h;
    h->magic = MAGIC;
    h->op = HELLO;
    h->count = h->seq = 0;
    h->crc = checksum(&w->frame);
    execute(w);
}

void serve(struct worker *w, transfer receive, transfer send) {
    struct frame *f = &w->frame;
    for (;;) {
        if (receive(&f->h, sizeof f->h)) return;
        // A serial adapter can reconnect in the middle of a frame. Search
        // for the next preamble without interpreting arbitrary payload sizes.
        while (f->h.magic != MAGIC) {
            uint8_t *header = (uint8_t *)&f->h;
            for (unsigned i = 1; i < sizeof(f->h); ++i) header[i-1] = header[i];
            if (receive(header+sizeof(f->h)-1,1)) return;
        }
        if (f->h.count > CHUNK) continue;
        if (f->h.count && receive(f->data, 4*f->h.count)) return;
        execute(w);
        if (send(f, sizeof f->h + 4*f->h.count)) return;
    }
}
