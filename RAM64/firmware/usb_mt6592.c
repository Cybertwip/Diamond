// SPDX-License-Identifier: GPL-2.0-only
// J36 Ultra OTG port, peripheral only. Board sequence adapted from
// device/j36-ultra/linux/j36_mt6592_usb_phy.c and the J36 MUSB patches.
#include "usb.h"
#include "power.h"
#ifdef RAM64_PANEL
#include "panel/api.h"
void latch_diamond(void);
#endif

#ifndef J36_LINK_TEST
#define REG32(a) (*(volatile uint32_t *)(uintptr_t)(a))
#define PHY(a) (*(volatile uint8_t *)(0x11210800u+(a)))
#define MAC8(a) (*(volatile uint8_t *)(0x11200000u+(a)))
#define MAC16(a) (*(volatile uint16_t *)(0x11200000u+(a)))
#define IDLE_PAUSE() __asm__ volatile("yield")
#define POOL_BARRIER() __asm__ volatile("dmb sy" ::: "memory")
#ifdef RAM64_PANEL
#include "mt6592_pwrap.h"
#include "../../device/j36-ultra/mvii-board/mt6592_board_j36.h"
// The paired LK has already initialized the keypad. Read B without
// touching clocks, PMIC configuration, or the panel extension.
static int held_b(void) {
    uint32_t clock;
    if (mt6592_pwrap_read(0x0040u,&clock) || (clock&1u)) return 0;
    const volatile uint16_t *kpd=(void *)0x10011000u;
    return (kpd[0x24/2]&1u) && !(kpd[0x04/2] & (1u<<MT6592_J36_KEY_B_MATRIX));
}
#endif
#endif
#define INDEX MAC8(0x0e)
#define POWER MAC8(1)
#define CSR0 MAC16(0x12)
#define TXCSR MAC16(0x12)
#define RXCSR MAC16(0x16)
#define COUNT MAC16(0x18)
#define FIFO(ep) MAC8(0x20u+4u*(ep))

static void delay(unsigned us) {
    // APXGPT4 is already running at 13 MHz in MVII LK.
    uint32_t start = REG32(0x10008048);
    for (unsigned limit=us*256+1000;limit;--limit)
        if (REG32(0x10008048)-start >= us*13) break;
}

static int phy_on(void) {
    // A gated MT6592 MAC can stall the APB. Do not probe before ungating.
    REG32(0x10209220) |= 1u<<26;
    REG32(0x10003010) = 3u<<17;
    delay(80);
    if (REG32(0x10003018) & (3u<<17)) return -1;
    PHY(0x1d) &= ~0x10;
    PHY(0x6b) &= ~4;
    PHY(0x6e) &= ~1;
    PHY(0x68) &= ~0xf4;
    PHY(0x69) &= ~0x3c;
    PHY(0x6a) &= ~0xbe;
    PHY(0x1a) &= ~0x80;
    PHY(0x22) &= ~3;
    PHY(6) = (PHY(6)&7) | 0x68;
    PHY(0x1a) |= 0x10;
    delay(800);
    PHY(0) |= 0x20;
    PHY(0x68) |= 8;
    PHY(0x6a) &= ~4;
    delay(800);
    PHY(0x6c) = (PHY(0x6c)&~0x10) | 0x2e;
    PHY(0x6d) |= 0x3e;
    delay(51000);

    // Recover HS slew trim from the frequency meter, default 4 on timeout.
    uint32_t control = REG32(0x11210f00), monitor = REG32(0x11210f10);
    unsigned trim = PHY(0x15), slew = 4;
    PHY(0x15) = trim | 128;
    delay(1);
    REG32(0x11210f10) = monitor | 256;
    REG32(0x11210f00) = 1024 | (1u<<24);
    for (int t=0;t<1000;t++) {
        if (REG32(0x11210f10)&1) {
            unsigned count = REG32(0x11210f0c);
            if (count) {
                // Nearest integer to 1024*48*28/1000 divided by count.
                for (slew=0;slew<7 && count<=2752 && count*(2*slew+1)<=2752;slew++) {}
            }
            break;
        }
        delay(20);
    }
    REG32(0x11210f00) = control;
    REG32(0x11210f10) = monitor;
    PHY(0x15) = (trim & 15) | (slew<<4);
    return 0;
}

static void put(unsigned ep, const uint8_t *src, unsigned n) {
    while (n--) FIFO(ep) = *src++;
}
static void get(unsigned ep, uint8_t *dst, unsigned n) {
    while (n--) *dst++ = FIFO(ep);
}

// FIFO addresses are in units of eight bytes. Keep TX/RX disjoint even
// when a high-speed hub negotiates full speed for this device.
static void endpoints(unsigned packet) {
    unsigned size = packet == 512 ? 6 : 3;
    INDEX = 1;
    MAC8(0x62) = size;
    MAC16(0x64) = 8;
    MAC8(0x63) = size;
    MAC16(0x66) = 72;
    MAC16(0x10) = packet;
    MAC16(0x14) = packet;
    TXCSR = 0x48; // clear toggle, flush
    RXCSR = 0x90;
    INDEX = 2;
    MAC8(0x62) = 1;
    MAC16(0x64) = 136;
    MAC16(0x10) = 16;
    TXCSR = 0x48;
    INDEX = 0;
}

struct ep0 {
    unsigned pos, left;
    int address, line;
};

static void control(struct usb *u, struct ep0 *e, unsigned tx_irq) {
    INDEX = 0;
    unsigned csr = CSR0;
    if (csr & 4) CSR0 = 0; // SENTSTALL
    if (csr & 16) {
        CSR0 = 128; // service SETUPEND before reading the replacement setup
        e->left = e->line = 0;
        e->address = -1;
        csr = CSR0;
    }
    if (e->address >= 0 && tx_irq) {
        MAC8(0) = e->address; // SET_ADDRESS status packet has been ACKed
        e->address = -1;
    }
    if (csr & 1) {
        unsigned n = COUNT & 127;
        uint8_t setup[8];
        if (n != (e->line ? 7u : 8u)) {
            CSR0 = 0x60;
            e->line = e->left = 0;
            return;
        }
        get(0,setup,n);
        if (e->line) {
            e->line = 0;
            usb_line(u,setup,n);
            CSR0 = 0x48;
            return;
        }
        u->packet = (POWER&0x10) ? 512 : 64;
        int result = usb_setup(u,setup);
        e->left = 0;
        if (result == USB_STALL) { CSR0 = 0x60; return; }
        if (result == USB_LINE) { e->line = 1; CSR0 = 0x40; return; }
        if (!result) {
            if (!setup[0] && setup[1] == 5) e->address = u->address;
            if ((!setup[0] && setup[1] == 9) || (setup[0] == 2 && setup[1] == 1))
                endpoints(u->packet);
            CSR0 = 0x48; // service RX, DATAEND
            return;
        }
        e->pos = 0;
        e->left = result;
        CSR0 = 0x40;
    }
    if (e->left && !(CSR0&2)) {
        unsigned n = e->left > USB_EP0 ? USB_EP0 : e->left;
        put(0,u->control+e->pos,n);
        e->pos += n;
        e->left -= n;
        CSR0 = e->left ? 2 : 10;
    }
}

// Give the host a clear detach between the preloader and the CDC device.
// Match the J36 gadget driver's 150 ms rearm interval. Never rearm an
// enumerated device merely because its host suspended the bus.
static void attach(struct usb *u, struct ep0 *e, struct worker *w) {
    POWER = 0;
    delay(150000);
    MAC8(0x60) &= ~3; // never request a host session or source VBUS
    MAC16(0x82) = MAC16(0x86) = 0;
    REG32(0x112000a4) = 0; // polled, no interrupts routed to GIC
    MAC8(0x0f) = 0;
    INDEX = 0;
    MAC8(0) = 0;
    // Discard pending preloader events before enabling the new session.
    MAC8(10) = MAC8(10);
    MAC16(2) = MAC16(2);
    MAC16(4) = MAC16(4);
    MAC16(6) = 7;
    MAC16(8) = 2;
    MAC8(11) = 0x27; // disconnect, reset, resume, suspend
    *e = (struct ep0){0,0,-1,0};
    usb_reset(u,w,0);
    POWER = 0x60; // HS enable, soft connect
}

// SET_CONFIGURATION can be followed immediately by suspend or another
// reset. Keep EP0 and power service live while the link settles, before
// the panel CRC, eMMC settings read and secondary CPU bring-up.
struct j36_startup {
    uint32_t since;
    unsigned waiting;
};
static int link_ready(struct j36_startup *s, uint32_t now, int configured, int suspended) {
    if (!configured || suspended) {
        s->waiting=0;
        return 0;
    }
    if (!s->waiting) s->since=now;
    // A stopped GPT must not prevent USB startup forever.
    if (s->waiting<2000000u) {
        ++s->waiting;
        if (now-s->since>=6500000u) s->waiting=2000000u;
    }
    return s->waiting>=2000000u;
}

#ifdef RAM64_POWER_STATS
// Configuration proves a data link, not a stable input under load. Apply
// the panel's existing J36 start/hold thresholds before powering MP1 and
// accepting bulk work. EP0 and the power service continue independently.
int lk_j36_charger_input_mv(void);
struct otg_supply { uint32_t last; unsigned sampled, good; };
static int otg_ready(struct otg_supply *s, uint32_t now, int active) {
    if (!active) {
        s->sampled=s->good=0;
        return 0;
    }
    if (!s->sampled || now-s->last>=1625000u) { // 125 ms at 13 MHz
        s->sampled=1;
        s->last=now;
        int mv=lk_j36_charger_input_mv();
        if (mv<(s->good==5 ? 4400 : 4600)) s->good=0;
        else if (s->good<5) ++s->good;
    }
    return s->good==5;
}
#endif

void usb_device(struct worker *w) {
    j36_step(3);
    // Nothing below may touch a gated USB controller. The local controls,
    // radio, and CPU power service can still run if the PHY fails to start.
    int peripheral=phy_on()==0;
    j36_step(peripheral ? 4 : 11);
    struct usb u;
    struct ep0 e={0,0,-1,0};
    uint8_t packet[USB_MPS];
    unsigned notified = 0, stage = 5, shown = 4, retries = 0;
    unsigned wireless=0, suspended=0, gated=0;
    struct j36_clock_guard clock = {0};
    j36_park_screen();
#ifdef RAM64_PANEL
    struct panel_client panel;
    unsigned cold=1, rescue=held_b(), waits=0;
#endif
    // Enumerate before reading settings or running any extension code.
    if (peripheral) attach(&u,&e,w);
    else { usb_reset(&u,w,0); j36_step(11); }
    uint32_t started = REG32(0x10008048);
    uint32_t activity = started, last_idle = started, last_clear = started;
    unsigned idle=0;
    struct j36_startup startup={0};
#ifdef RAM64_POWER_STATS
    struct otg_supply supply={0};
#endif
#ifdef RAM64_PANEL
    uint32_t attached=started;
#endif
    for (;;) {
        uint32_t now = REG32(0x10008048);
        j36_poll_power(w,&clock,now);
        // A gated APB read can hang CPU0, including the PMIC service.
        // The boot check in phy_on() does not cover a later idle transition.
        // Discard partial requests and wait for the clocks to return without
        // probing the MAC or re-running PHY calibration on a live cable.
        if (peripheral && (REG32(0x10003018) & (3u<<17))) {
            peripheral=0;
            gated=1;
            usb_reset(&u,w,0);
            e=(struct ep0){0,0,-1,0};
            notified=0;
            stage=11;
        } else if (gated && !(REG32(0x10003018) & (3u<<17))) {
            attach(&u,&e,w);
            gated=suspended=retries=0;
            peripheral=1;
            stage=5;
            started=now;
        }
        uint8_t events = peripheral ? MAC8(10) : 0;
        uint16_t tx = peripheral ? MAC16(2) : 0, rx = peripheral ? MAC16(4) : 0;
        if (events || tx || rx) {
            // Before startup, keep enumeration responsive. Once running,
            // an idle HELLO must not start a second of continuous polling.
            // Endpoint events and unfinished transfers bypass idle below.
            if (!wireless && !w->words) {
                activity=now;
                idle=0;
            }
        } else if (idle || w->state==1 || now-activity >= 13000000u) {
            // Latch idle across GPT wrap. Avoid touching the panel, memory
            // and endpoint FIFOs at full polling speed for a quiet host.
            // USB events always bypass this delay, as do outstanding frames.
            idle=1;
            for (unsigned i=0;i<256;i++) IDLE_PAUSE();
            if (now-last_idle<13000u && !clock.stalled && w->words &&
                w->cleared==w->words && !e.left && !u.rx && !u.remaining && !u.zlp)
                continue;
            last_idle=now;
        }
        // MTK glue latches endpoint events until acknowledged.
        if (events) MAC8(10) = events;
        if (tx) MAC16(2) = tx;
        if (rx) MAC16(4) = rx;
        // A coalesced endpoint completion can predate the suspend edge.
        if (events & 0x26) suspended=0;
        else if (events & 1) suspended=1;
        else if (tx || rx) suspended=0;
        if (events & 0x24) { // bus reset or disconnect
            usb_reset(&u,w,POWER&0x10);
            MAC8(0) = 0;
            e.address = -1;
            e.left = e.line = notified = 0;
            stage = events & 4 ? 6 : 5;
            started = REG32(0x10008048);
        }
        if (tx & 1) stage = 7;
        if (peripheral) control(&u,&e,tx&1);
        int ready=link_ready(&startup,now,u.configured,suspended);
        int weak=0;
#ifdef RAM64_POWER_STATS
        // On Wi-Fi the panel already samples the same input. Switching
        // back to bulk requires a fresh set of samples.
        int check_usb=!wireless || !w->words;
        int stable=otg_ready(&supply,now,check_usb && u.configured && !suspended &&
                             !w->power_retry && w->hold_status>=0);
        weak=ready && check_usb && !stable;
        ready=ready && !weak;
#endif
#ifdef RAM64_PANEL
        if (cold) {
            // A charger or a missing USB controller must still reach Wi-Fi.
            // Bound this delay even if GPT stops. A bus reset cannot extend it.
            if (peripheral && !ready && now-attached<2u*13000000u &&
                ++waits<8000000u) continue;
            cold=0;
            rescue=rescue && held_b();
            panel.call=NULL;
            if (!rescue) panel_begin(&panel,w,(void *)0x82700000u);
            if (!u.configured) {
                j36_park_screen();
                if (!peripheral) j36_step(11);
            }
        }
        // A running worker can outlive a USB reset or suspend. Requalify
        // the data link after each one before starting any radio work.
        panel.io.power_blocked=gated || (u.configured ? !ready : u.address!=0) || w->hold_status<0 ||
                               (w->words && w->cleared<w->words);
#ifdef RAM64_POWER_STATS
        panel.io.power_blocked |= w->power_retry;
#endif
        unsigned controls=rescue ? 0 : panel_poll(&panel,u.configured);
        unsigned prefer_wifi=!!(controls&PREFER_WIFI);
        // Keep the configured high-power USB connection on batteryless
        // boards. Only the bulk endpoints carry jobs, never EP0.
        if (wireless!=prefer_wifi) {
            // A partial USB request must never survive a transport switch.
            usb_clear(&u);
            if (u.configured) {
                INDEX=1;
                TXCSR=8; // flush queued bulk bytes, preserve endpoint toggles
                RXCSR=16;
            }
            notified=0;
            wireless=prefer_wifi;
#ifdef RAM64_POWER_STATS
            if (!wireless) ready=0;
#endif
            // Don't overlap the first radio stages with the one-second
            // busy-poll tail of the last USB job. EP0 still bypasses idle.
            if (wireless) idle=1;
        }
        if (!w->words && wireless && !panel.io.power_blocked && !gated && (!u.configured || ready)) {
            if (usb_start_worker(w)) { j36_step(10); return; }
            panel.io.redraw=1;
            shown=~0u;
        }
        if (controls&RESTORE) {
            if (w->words) latch_diamond();
            else j36_park_screen();
            shown=~0u;
        }
#endif
        if (!w->words && u.configured && ready) {
            if (usb_activate(&u) < 0) { j36_step(10); return; }
#ifdef RAM64_PANEL
            // Worker startup latches the diamond over any visible menu.
            panel.io.redraw=1;
#endif
            shown = 4;
        }
        // Handle EP0 immediately, but leave bulk OUT in the FIFO until
        // there is no unsanitized RAM reachable by a request.
        if (w->words && w->cleared < w->words && (!suspended || wireless) &&
            (now-last_clear>=1625u || clock.stalled)) {
            // At most one 16 KiB scrub per 125 us, instead of a continuous
            // 24 MiB burst immediately after powering the second cluster.
            last_clear=now;
            if (j36_clear_next(w)) {
                POOL_BARRIER();
                w->state = 1;
            }
        }
        int cleared = w->words && w->cleared == w->words;
        unsigned code = w->hold_status < 0 ? 9 : weak ? 18 : !u.configured ? stage : cleared ? 0 : 8;
#ifdef RAM64_PANEL
        if (wireless && cleared && w->hold_status>=0) code=0;
        if (!(controls&SHOWING))
#endif
        if ((w->words || weak) && shown != code) { j36_step(code); shown = code; }
        if (peripheral && !wireless && stage == 5 && !u.configured && retries < 2 &&
            REG32(0x10008048)-started >= 5u * 13000000u) {
            attach(&u,&e,w);
            started = REG32(0x10008048);
            ++retries;
        }
        if (!u.configured || !cleared || suspended) continue;
        if (wireless) {
            // EP0 remains available. Drain stale host writes without issuing
            // a second job or allowing queued bytes into the next USB session.
            INDEX=1;
            if (RXCSR&1) RXCSR=16;
            continue;
        }
        if (!ready) continue;
        if (!notified) {
            static const uint8_t carrier[] = {0xa1,0x20,0,0,0,0,2,0,3,0};
            INDEX = 2;
            if (!(TXCSR&1)) {
                put(2,carrier,sizeof carrier);
                TXCSR = 1;
                notified = 1;
            }
        }
        INDEX = 1;
        if (TXCSR&1) continue;
        int n = usb_transmit(&u,packet);
        if (n >= 0) {
            put(1,packet,n);
            TXCSR = 1;
        } else if (RXCSR&1) {
            unsigned count = COUNT;
            if (count > u.packet) { RXCSR = 16; usb_clear(&u); continue; }
            get(1,packet,count);
            RXCSR = 0;
            usb_receive(&u,packet,count);
        }
    }
}
