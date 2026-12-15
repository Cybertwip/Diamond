// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
#pragma once
#include <stdint.h>
#include <stddef.h>

#define MAGIC 0x314d3652u /* R6M1, little endian */
#define CHUNK 4096u
#define WORDS (POOL_MIB * 262144u)
#define DIM 512u
#ifdef RAM64_BANKED
// One initialization bit per 64 KiB physical page in the 1 GiB profile.
#define PAGE_WORDS 16384u
#define MAP_WORDS ((1u << 30) / (4u * PAGE_WORDS * 32u))
#endif
enum op { HELLO, PUT, GET, ZERO, MATMUL, ADD, MUL, RELU, SOFTMAX, RMSNORM, SILU, LAYERNORM, GELU, SAVE, LOAD };
enum status { OK, BAD_CRC, BAD_OP, BAD_LENGTH, BAD_RANGE, OVERLAP, BAD_SHAPE, DISK_IO };
struct header {
    uint32_t magic, seq, op, a, b, out, m, n, k, count, crc;
};
_Static_assert(sizeof(struct header) == 44, "wire layout");
struct frame {
    struct header h;
    float data[CHUNK];
};
// Trusted loader contract. Valid even if only RAM is supplied. A filesystem
// must provide a new private, zero-filled temporary file, never a raw device.
struct resources {
    uint32_t ram_words;  // contiguous words starting at worker.ram, 0 for default
    uint64_t (*available)(void);
    int (*reserve)(uint64_t bytes);
    int (*io)(int write, uint64_t offset, void *data, uint32_t size);
};
// A monitor can service requests by copying frames here and ringing the doorbell.
struct worker {
    volatile uint32_t state;
    uint32_t solved;
    const struct resources *resources;
    struct frame frame;
    uint32_t words;
    uint64_t storage;
#if BOARD == 1 && defined(USB_DEVICE)
    uint32_t charger_active, charger_ticks, cleared; // in alignment padding
    int hold_status;
#elif BOARD == 2
    uint32_t display_addr, usb_step;
#endif
#ifdef RAM64_BANKED
    uint32_t *initialized; // NULL on monitor and relocated entries
#endif
#ifdef RAM64_SMP
    uint32_t cores;
    // CPU2 HELLO diagnostics fit into the original mailbox padding.
    uint32_t smp_detail;
    uint8_t smp_error, smp_released, smp_signalled, smp_online;
    uint8_t smp_last;
#endif
#ifdef RAM64_POWER_STATS
    uint8_t power_retry;
    uint32_t power_checks, power_errors, power_skipped, power_restored, power_no_input;
#endif
#if __STDC_HOSTED__
    _Alignas(64) float ram[WORDS];
#else
    _Alignas(64) float ram[];
#endif
};
#if !__STDC_HOSTED__
_Static_assert(offsetof(struct worker,ram) == 16512, "boot result offset");
_Static_assert(offsetof(struct worker,frame) == 12, "mailbox frame offset");
#endif
typedef int (*transfer)(void *, uint32_t);
void configure(struct worker *, const struct resources *);
void serve(struct worker *, transfer receive, transfer send);
void execute(struct worker *);
void ready(struct worker *);
enum status compute_job(struct worker *);
int startup_job(struct worker *);
