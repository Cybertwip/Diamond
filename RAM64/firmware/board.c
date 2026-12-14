// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
#include "usb.h"
#include "power.h"

#if BOARD == 2
void pixi_latch(struct worker *);
#endif

#if BOARD == 1
#include "mt6592_uart.h"
// Diamond MVII LK's live 640x480 RGBA scanout. It owns display setup.
// Avoid the physical address entirely on a relocated/monitor launch.
static void latch_diamond(void) {
    volatile uint32_t *fb = (void *)0x82700000u;
    for (int y = -240; y < 240; ++y) {
        for (int x = -320; x < 320; ++x) {
            int ax = x < 0 ? -x : x;
            uint32_t color = 0xff0b1918;
            if (y >= -52 && y <= 72 && ax <= (y < -13 ? y+100 : 74-y)) {
                if (y < -15) color = ax < 32 ? 0xff8bf9d7 : 0xff36cfab;
                else if (y >= -11) color = ax*2 < 72-y ? 0xff58e0bf : 0xff13997c;
            }
            *fb++ = color;
        }
    }
    __asm__ volatile("dsb sy" ::: "memory");
}

// Explicit UART entry only. Reuse the J36 loader's UART configuration,
// but transfer binary frames without its console newline conversion.
static volatile uint32_t *const uart = (void *)MT6592_DEBUG_UART_BASE;
int uart_read(void *p, uint32_t n) {
    uint8_t *buf = p;
    while (n--) {
        while (!(uart[5] & 1)) {}
        *buf++ = uart[0];
    }
    return 0;
}
int uart_write(void *p, uint32_t n) {
    uint8_t *buf = p;
    while (n--) {
        while (!(uart[5] & 32)) {}
        uart[0] = *buf++;
    }
    return 0;
}
#endif

void boot(struct worker *w, transfer receive, transfer send, const struct resources *resources) {
    // The loader owns DRAM training and display setup.
    volatile uint8_t *p = (void *)w;
    for (size_t i = 0; i < offsetof(struct worker,ram); ++i) p[i] = 0;
#if BOARD == 1 && defined(USB_DEVICE)
    if (!receive && (uintptr_t)w == 0x80018000u) {
        w->charger_active = 1;
        w->charger_ticks = *(volatile uint32_t *)0x10008048u;
        lk_park_charger_service();
    }
#endif
    configure(w,resources);
    int standalone = !receive;
#if BOARD == 1
    standalone |= receive == uart_read;
#endif
    if (standalone) {
        if (startup_job(w)) {
            w->state = 3;
            return;
        }
        ready(w);
    }
#if BOARD == 1
    if ((uintptr_t)w == 0x80018000u && (!receive || receive == uart_read))
        latch_diamond();
#elif BOARD == 2
    if (standalone && (uintptr_t)w == 0x80018000u) pixi_latch(w);
#endif
    if (receive && send) {
#if BOARD == 1
        if (receive == uart_read) {
            __asm__ volatile("dmb sy" ::: "memory");
            w->state = 1;
            mt6592_uart_init();
        }
#endif
        serve(w, receive, send);
        return;
    }

#ifdef USB_DEVICE
    // Only a physical reset at the board address owns the controller.
    // The stream loader (including QEMU) supplies its own transport.
    if ((uintptr_t)w == (BOARD == 3 ? 0x18000u : 0x80018000u)) {
        __asm__ volatile("dmb sy" ::: "memory");
        w->state = 1;
        usb_device(w);
        // A clock or controller timeout leaves the mailbox usable.
    }
#endif
    for (;;) {
        __asm__ volatile("dmb sy" ::: "memory");
        w->state = 1; // ready, response from the previous request is valid
        __asm__ volatile("dsb sy; sev" ::: "memory");
        while (w->state != 2) {
#if BOARD == 1 && defined(USB_DEVICE)
            if (w->charger_active) {
                service_power(w);
                __asm__ volatile("yield");
                continue;
            }
#endif
            __asm__ volatile("wfe" ::: "memory");
        }
        __asm__ volatile("dmb sy" ::: "memory");
        execute(w);
    }
}
