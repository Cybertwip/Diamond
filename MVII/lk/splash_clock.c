/* SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later */
#include <stdint.h>
#include "mt6592_disp_hw.h"

static inline void splash_fill(unsigned int *dst, unsigned int color, int words)
{
    while (words--) *dst++ = color;
}
#include "../../device/j36-ultra/linux/j36_splash_diamond.h"

static struct diamond_history previous;
static volatile int kernel_scanout;
void lk_splash_reset(void) { previous.valid = 0; }
int lk_splash_zoom(int zoom, int axis, unsigned elapsed_ticks)
{
    static int fraction;
    return diamond_zoom(zoom, axis, elapsed_ticks / 13, &fraction);
}
void lk_splash_diamond(uint32_t fb, unsigned phase, int zoom, unsigned tint, int stage)
{
    int full = !previous.valid;
    diamond_draw(&previous, (unsigned int *)fb, phase, zoom, tint, stage);
    /* zImage enables the data cache over DRAM, including the live scanout. */
    if (kernel_scanout) {
        for (int y=full ? 0 : SPLASH_TOP; y<(full ? 480 : SPLASH_BOTTOM); ++y) {
            uintptr_t start=(fb+4*(y*SPLASH_WIDTH+(full ? 0 : SPLASH_LEFT))) & ~(uintptr_t)63;
            uintptr_t end=fb+4*(y*SPLASH_WIDTH+(full ? SPLASH_WIDTH : SPLASH_RIGHT));
            for (uintptr_t p=start;p<end;p+=64)
                __asm__ volatile("mcr p15, 0, %0, c7, c10, 1" : : "r"(p) : "memory");
        }
    }
    __asm__ volatile("dsb sy" ::: "memory");
}

extern void lk_splash_frame(uint32_t now, uint32_t elapsed);
extern volatile unsigned lk_splash_pio_active;
#define REG32(addr) (*(volatile uint32_t *)(uintptr_t)(addr))
#define FRAME_TICKS (13000000u / 60)
#define TICKS REG32(0x10008048)
static volatile uint32_t last_frame, last_irq, frame_finished, work_ticks;
static volatile int running, deferred;

static uint32_t mask_irq(void)
{
    uint32_t flags;
    __asm__ volatile("mrs %0, cpsr\n cpsid i" : "=r"(flags) :: "memory");
    return flags;
}

static void present(uint32_t now)
{
    uint32_t elapsed = now - last_frame;
    last_frame = now;
    deferred = 0;
    lk_splash_frame(now, elapsed);
    /* The frame IRQ preempts the only CPU loading and unpacking Linux.
     * Give the loader at least three times each frame's render cost before
     * painting another one. Cheap frames still run at panel refresh. */
    uint32_t end = TICKS;
    frame_finished = end;
    work_ticks = (end - now) * 3;
}

static int frame_due(uint32_t now, uint32_t interval)
{
    return now - last_frame >= interval && now - frame_finished >= work_ticks;
}

#if defined(MVII_J36_LK_JD9365) && !MVII_LK_DISPLAY_TEST
/* RDMA0 frame-end on J36 is active-low SPI 184, GIC INTID 216. Linux
 * programs the same entry through the MT6592 sysirq polarity controller. */
enum { RDMA_IRQ = 216, BANK = RDMA_IRQ / 32, BIT_IN_BANK = 1u << (RDMA_IRQ % 32),
       FRAME_END = 1u << 2 };
#define DIST(offset) REG32(0x10211000u + (offset))
#define CPU(offset) REG32(0x10212000u + (offset))
#define POLARITY REG32(0x10200220u + 4 * (BANK - 1))
#define RDMA(offset) REG32(MTK_RDMA0_BASE + (offset))
static struct {
    uint32_t banks, enabled[32], sgi_priority[4], dist, cpu, mask;
    uint32_t group, target, priority, config, polarity, rdma;
} inherited;

static void arm_frame_irq(void)
{
    unsigned int i;
    unsigned int banks = (DIST(4) & 31) + 1;
    if (banks <= BANK) return;
    inherited.banks = banks;
    inherited.dist = DIST(0);
    inherited.cpu = CPU(0);
    inherited.mask = CPU(4);
    inherited.group = DIST(0x80 + BANK * 4);
    inherited.target = DIST(0x800 + RDMA_IRQ);
    inherited.priority = DIST(0x400 + RDMA_IRQ);
    inherited.config = DIST(0xc00 + (RDMA_IRQ / 16) * 4);
    inherited.polarity = POLARITY;
    inherited.rdma = RDMA(MTK_RDMA_INT_ENABLE);
    /* LK has one running CPU and no other IRQ consumers. Leave pending
     * firmware sources pending and restore their enables at handoff. */
    for (i = 0; i < banks; i++) {
        inherited.enabled[i] = DIST(0x100 + i * 4);
        DIST(0x180 + i * 4) = inherited.enabled[i];
    }
    for (i = 0; i < 4; i++) {
        inherited.sgi_priority[i] = DIST(0x400 + i * 4);
        DIST(0x400 + i * 4) = 0xf0f0f0f0; /* SGIs cannot be disabled */
    }
    RDMA(MTK_RDMA_INT_ENABLE) = FRAME_END;
    RDMA(MTK_RDMA_INT_STATUS) = ~((uint32_t)FRAME_END);
    DIST(0x80 + BANK * 4) = inherited.group & ~BIT_IN_BANK;
    DIST(0x800 + RDMA_IRQ) = (inherited.target & ~255u) | 1; /* CPU0 */
    DIST(0x400 + RDMA_IRQ) = inherited.priority & ~255u;
    DIST(0xc00 + (RDMA_IRQ / 16) * 4) = inherited.config & ~(2u << (2 * (RDMA_IRQ % 16)));
    POLARITY = inherited.polarity | BIT_IN_BANK;
    DIST(0x280 + BANK * 4) = BIT_IN_BANK;
    DIST(0x100 + BANK * 4) = BIT_IN_BANK;
    DIST(0) = inherited.dist | 1;
    CPU(4) = 0x10;
    CPU(0) = 1;
    __asm__ volatile("dsb sy\n isb\n cpsie i" ::: "memory");
}

void lk_splash_irq(void)
{
    uint32_t ack = CPU(0x0c);
    unsigned int id = ack & 1023;
    if (id >= 1020) return;
    if (id == RDMA_IRQ) {
        uint32_t now = TICKS;
        if (RDMA(MTK_RDMA_INT_STATUS) & FRAME_END) {
            last_irq = now;
            if (lk_splash_pio_active) deferred = 1;
            else if (frame_due(now, FRAME_TICKS / 2)) present(now);
        } else {
            /* Silent or incorrectly routed panel IRQ. Keep the loader live. */
            DIST(0x180 + BANK * 4) = BIT_IN_BANK;
        }
        /* Coalesce overruns; return CPU time to the loader every refresh. */
        RDMA(MTK_RDMA_INT_STATUS) = ~((uint32_t)FRAME_END);
    }
    __asm__ volatile("dsb sy" ::: "memory");
    CPU(0x10) = ack;
}

static void disarm_frame_irq(void)
{
    if (!inherited.banks) return;
    DIST(0x180 + BANK * 4) = BIT_IN_BANK;
    RDMA(MTK_RDMA_INT_ENABLE) = 0;
    RDMA(MTK_RDMA_INT_STATUS) = ~((uint32_t)FRAME_END);
    DIST(0x280 + BANK * 4) = BIT_IN_BANK;
    POLARITY = inherited.polarity;
    DIST(0xc00 + (RDMA_IRQ / 16) * 4) = inherited.config;
    DIST(0x400 + RDMA_IRQ) = inherited.priority;
    DIST(0x800 + RDMA_IRQ) = inherited.target;
    DIST(0x80 + BANK * 4) = inherited.group;
    for (unsigned int i = 0; i < 4; i++)
        DIST(0x400 + i * 4) = inherited.sgi_priority[i];
    for (unsigned int i = 0; i < inherited.banks; i++)
        DIST(0x100 + i * 4) = inherited.enabled[i];
    CPU(4) = inherited.mask;
    CPU(0) = inherited.cpu;
    DIST(0) = inherited.dist;
    RDMA(MTK_RDMA_INT_ENABLE) = inherited.rdma;
    __asm__ volatile("dsb sy\n isb" ::: "memory");
    inherited.banks = 0;
}
#else
static void arm_frame_irq(void) {}
static void disarm_frame_irq(void) {}
#endif

void lk_splash_clock_start(void)
{
    last_frame = last_irq = frame_finished = TICKS;
    work_ticks = 0;
    running = 1;
    arm_frame_irq();
}

void lk_splash_clock_stop(void)
{
    mask_irq();
    running = 0;
    disarm_frame_irq();
}

/* Service a deferred PIO frame or keep animating if no frame IRQ arrived.
 * Normally the storage and SHA paths do no rendering at all. */
static int fallback_due(uint32_t now)
{
    return running && !lk_splash_pio_active && frame_due(now, FRAME_TICKS) &&
           (deferred || now - last_irq >= 3 * FRAME_TICKS);
}

void lk_splash_clock_poll(void)
{
    if (!fallback_due(TICKS)) return;
    uint32_t flags = mask_irq();
    uint32_t now = TICKS;
    if (fallback_due(now)) present(now);
    if (!(flags & 0x80)) __asm__ volatile("cpsie i" ::: "memory");
}

void lk_kernel_splash_start(void)
{
    kernel_scanout=1;
    lk_splash_clock_start();
}

extern void lk_splash_style(uint32_t *style);
void lk_kernel_splash_stop(uint32_t *style)
{
    lk_splash_clock_stop();
    kernel_scanout=0;
    lk_splash_style(style);
}
