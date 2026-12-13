/* SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later */
/* Polling OHCI for the QEMU Versatile/PB test only. The MT5387 USB
 * controller has its own register map and must provide its own host ops. */
#include "usb_storage.h"
#include "native.h"
#include <stddef.h>

#define REG32(addr) (*(volatile uint32_t *)(addr))
#define PCI(n) REG32(0x42006000u + (n)) /* fixed slot 12 */
#define HC(n) REG32(0x51000000u + (n))  /* window 2 + BAR0 */
#define TIMER(n) REG32(0x101e2020u + (n)) /* SP804, second timer */

enum { CONTROL = 4, COMMAND = 8, STATUS = 12, HCCA = 0x18, CTRL_HEAD = 0x20,
       BULK_HEAD = 0x28, INTERVAL = 0x34, PORT = 0x54, OPERATIONAL = 0x80 };
enum { SETUP = 0, OUT = 1, IN = 2, DATA0 = 2, DATA1 = 3 };

struct endpoint { uint32_t config, tail, head, next; };
struct transfer { uint32_t config, data, next, end; };
static _Alignas(256) volatile uint32_t hcca[64];
static _Alignas(16) volatile struct endpoint ed;
static _Alignas(16) volatile struct transfer td[4];
static uint32_t toggles[2];

static unsigned ticks(void) { return ~TIMER(4); }
static void wait_ms(void *context, unsigned ms) {
    (void)context;
    unsigned start = ticks();
    while (ticks()-start < ms*1000) {}
}

static uint32_t dma(const volatile void *address) { return (uintptr_t)address; }

static void describe(unsigned index, unsigned pid, unsigned toggle, const uint8_t *data, unsigned n) {
    td[index] = (struct transfer){
        0xf0000000u | (toggle << 24) | (pid << 19),
        n ? dma(data) : 0, dma(&td[index+1]), n ? dma(data)+n-1 : 0
    };
}

static int submit(unsigned address, unsigned ep, unsigned mps, unsigned n) {
    unsigned bulk = ep != 0;
    uint32_t *carry = &toggles[!!(ep & 128)];
    if (mps > 64 || !(HC(PORT) & 2)) return -1;
    ed = (struct endpoint){address | ((ep & 15) << 7) | (mps << 16),
                           dma(&td[n]), dma(td) | (bulk ? *carry : 0), 0};
    hcca[33] = 0;
    HC(STATUS) = 0x7f;
    HC(bulk ? BULK_HEAD : CTRL_HEAD) = dma(&ed);
    HC(CONTROL) = OPERATIONAL | (bulk ? 32 : 16);
    HC(COMMAND) = bulk ? 4 : 2;
    unsigned start = ticks();
    while (!(HC(STATUS) & 2)) {
        if ((HC(STATUS) & 16) || ticks()-start >= 1500000) {
            HC(CONTROL) = OPERATIONAL;
            board_log("OHCI transfer timed out or halted");
            return -1;
        }
    }
    HC(CONTROL) = OPERATIONAL;
    if ((ed.head & 1) || (ed.head & ~3u) != ed.tail) return -1;
    for (unsigned i = 0; i < n; ++i) {
        if ((td[i].config >> 28) || td[i].data) return -1;
    }
    if (bulk) *carry = ed.head & 2;
    return 0;
}

static int control(void *context, unsigned address, unsigned mps, const uint8_t setup[8],
                   uint8_t *data) {
    (void)context;
    unsigned size = setup[6] | ((unsigned)setup[7] << 8);
    unsigned n = 0;
    describe(n++, SETUP, DATA0, setup, 8);
    if (size) describe(n++, IN, DATA1, data, size);
    describe(n++, size ? OUT : IN, DATA1, NULL, 0);
    return submit(address, 0, mps, n) ? -1 : (int)size;
}

static int bulk(void *context, unsigned address, unsigned ep, unsigned mps,
                uint8_t *data, unsigned size) {
    (void)context;
    if (!size || size > 8192-(dma(data)&4095)) return -1;
    describe(0, ep & 128 ? IN : OUT, 0, data, size);
    return submit(address, ep, mps, 1) ? -1 : (int)size;
}

int versatile_usb_open(struct tv_msc *disk) {
    TIMER(0) = 0xffffffffu;
    TIMER(8) = 0x82;
    if ((PCI(8) >> 8) != 0x0c0310) return -1;
    PCI(0x10) = 0x01000000;
    PCI(4) = 6; /* memory space and bus mastering */
    if ((HC(0) & 0xff) != 0x10) return -1;
    HC(COMMAND) = 1;
    wait_ms(NULL, 2);
    if (HC(COMMAND) & 1) return -1;
    HC(0x14) = 0xffffffffu;
    HC(HCCA) = dma(hcca);
    HC(INTERVAL) = 0x27782edf;
    HC(CONTROL) = OPERATIONAL;
    HC(PORT) = 1u << 8;
    wait_ms(NULL, 100);
    if (!(HC(PORT) & 1)) return -1;
    HC(PORT) = 16;
    wait_ms(NULL, 60);
    if ((HC(PORT) & 19) != 3) return -1;
    board_log("Versatile/PB USB host ready");
    const struct tv_usb_host host = {.wait_ms = wait_ms, .control = control, .bulk = bulk};
    return tv_msc_open(disk, &host);
}

void versatile_usb_stop(void) {
    HC(CONTROL) = 0;
    PCI(4) = 0;
    TIMER(8) = 0;
}
