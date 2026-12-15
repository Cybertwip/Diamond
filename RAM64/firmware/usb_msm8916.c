// SPDX-License-Identifier: GPL-2.0-only
// Pixi 7 / 9006W, USB HS peripheral. ChipIdea queue heads and one dTD per
// direction. Assumes aboot handed off powered PHY rails and uncached DRAM.
#include "usb.h"
#include "pixi_park.h"
#ifdef RAM64_PANEL
#include "panel/api.h"
#endif

#define BIT(n) (1u<<(n))
#define REG(addr) (*(volatile uint32_t *)(uintptr_t)(addr))
#define GCC(n) REG(0x01800000u+(n))
#define CI(n) REG(0x078d9000u+(n))
#define CMD CI(0x140)
#define STATUS CI(0x144)
#define VIEW CI(0x170)
#define PORT CI(0x184)
#define MODE CI(0x1a8)
#define SETUP CI(0x1ac)
#define PRIME CI(0x1b0)
#define FLUSH CI(0x1b4)
#define ACTIVE CI(0x1b8)
#define DONE CI(0x1bc)
#define CTRL(ep) CI(0x1c0+4*(ep))

enum { CTRL_OUT, CTRL_IN, DATA_OUT, DATA_IN, UNUSED, NOTIFY, SLOTS };
struct dma_area {
    uint32_t qh[32][16];
    uint32_t td[SLOTS][8];
    _Alignas(512) uint8_t data[SLOTS][512];
};
// Private 8 KiB below the 0x81000000 ramdisk, beyond the 12 MiB pool.
#define DMA ((volatile struct dma_area *)0x80d00000u)
_Static_assert(sizeof(struct dma_area) <= 8192, "DMA window");
_Static_assert(0x80018000u+offsetof(struct worker,ram)+4*WORDS <= 0x80d00000u,
               "USB overlaps RAM pool");

static void barrier(void) { __asm__ volatile("dsb sy" ::: "memory"); }
static int wait_reg(volatile uint32_t *p, uint32_t mask, uint32_t value) {
    for (unsigned i=0;i<500000;i++) if ((*p&mask)==value) return 0;
    return -1;
}

static uint32_t ticks(void) {
    uint32_t lo,hi;
    __asm__ volatile("mrrc p15,1,%0,%1,c14":"=r"(lo),"=r"(hi));
    return lo;
}
static void delay(unsigned us) {
    uint32_t start = ticks(); // 19.2 MHz architectural timer
    for (unsigned i=0;i<us*256+1024;i++) if (ticks()-start >= us*20) break;
}

// Indicators are latched only at transitions, independent of USB and UART.
void pixi_step(struct worker *, unsigned);
static int ulpi(unsigned addr, uint8_t value) {
    // LK issues RUN directly when the PHY is already synchronous.
    if (!(VIEW&BIT(27))) {
        VIEW = BIT(31)|BIT(29);
        if (wait_reg(&VIEW,BIT(31),0)) return -1;
    }
    VIEW = BIT(30)|BIT(29)|(addr<<16)|value;
    return wait_reg(&VIEW,BIT(30),0);
}

static int branches(void) {
    GCC(0x41008) |= 1;
    GCC(0x41004) |= 1;
    return wait_reg(&GCC(0x41008),BIT(31),0) || wait_reg(&GCC(0x41004),BIT(31),0);
}

static int clocks(struct worker *w) {
    // MSM8916 LK hsusb_clock_init: set the source, cycle both branches
    // around the core reset, leave the loader's PHY and PMIC rails alone.
    pixi_step(w,1);
    GCC(0x45000) |= 1;
    if (wait_reg(&GCC(0x2101c),BIT(17),BIT(17))) return -1;
    pixi_step(w,2);
    GCC(0x41008) |= 1;
    GCC(0x41014) = (GCC(0x41014)&~0x371fu) | 0x113; // GPLL0 / 10
    GCC(0x41010) |= 1;
    if (wait_reg(&GCC(0x41010),1,0)) return -1;
    pixi_step(w,3);
    if (branches()) return -1;
    delay(20000);
    GCC(0x41008) &= ~1u;
    GCC(0x41004) &= ~1u;
    delay(20000);
    GCC(0x41000) |= 1;
    delay(20000);
    GCC(0x41000) &= ~1u;
    delay(20000);
    GCC(0x4102c) |= 1;
    if (branches()) return -1;
    delay(1000);
    return 0;
}

static int start(struct worker *w) {
    if (clocks(w)) return -1;
    pixi_step(w,4);
    // Only enable DMA on a non-LPM CI peripheral with enough endpoints.
    if ((CI(0x100)&255)!=0x40 || (CI(0x108)&BIT(17)) ||
        !(CI(0x124)&128) || (CI(0x124)&31)<3) return -1;
    pixi_step(w,5);
    CMD = BIT(19)|2;
    delay(20000);
    if (wait_reg(&CMD,2,0)) return -1;
    PORT = BIT(31); // select ULPI after link reset
    delay(1000);
    pixi_step(w,6);
    // Board-captured qcom,init-seq. Pulse POR after loading the tuning.
    if (ulpi(0x80,0x44) || ulpi(0x81,0x62) ||
        ulpi(0x82,0x24) || ulpi(0x83,0x13)) return -1;
    CI(0x240) |= 1;
    delay(100);
    CI(0x240) &= ~1u;
    delay(1000);
    pixi_step(w,7);
    if (ulpi(0x89,1) || ulpi(0x97,3)) return -1;
    CI(0xa0) = (CI(0xa0)&~BIT(19)) | BIT(7);
    CMD |= BIT(25);
    CI(0x90) &= ~7u; // SBUSCFG.AHBBRST, distinct from BURSTSIZE
    CI(0x98) = 8;
    CI(0x9c) &= ~BIT(4);
    pixi_step(w,8);
    MODE = 2|8|16;
    if (wait_reg(&MODE,3,2)) return -1;
    CI(0x148) = 0;
    STATUS = STATUS;
    return 0;
}

static int high_speed(void) {
    unsigned p=PORT;
    return ((p>>26)&3)==2 || (p&BIT(9));
}

static unsigned mask(unsigned slot) { return BIT((slot>>1)+16*(slot&1)); }

static int flush(unsigned bits) {
    for (unsigned i=0;i<8;i++) {
        FLUSH = bits;
        if (wait_reg(&FLUSH,bits,0)) return -1;
        if (!(ACTIVE&bits)) { DONE = bits; return 0; }
    }
    return -1;
}

static void head(unsigned slot, unsigned size) {
    volatile uint32_t *q = DMA->qh[slot];
    q[0] = (size<<16)|BIT(29)|(slot==CTRL_OUT ? BIT(15):0);
    q[2] = 1;
    q[3] = 0;
}

static int queue(unsigned slot, unsigned n) {
    volatile uint32_t *d = DMA->td[slot], *q = DMA->qh[slot];
    unsigned bit = mask(slot);
    if (n>512 || ((PRIME|ACTIVE)&bit)) return -1;
    d[0] = 1;
    d[1] = (n<<16)|BIT(15)|BIT(7);
    d[2] = (uintptr_t)DMA->data[slot]; // packet cannot cross 4 KiB
    q[2] = (uintptr_t)d;
    q[3] = 0;
    barrier();
    PRIME = bit;
    return wait_reg(&PRIME,bit,0);
}

static int send(unsigned slot,const uint8_t *src,unsigned n) {
    for (unsigned i=0;i<n;i++) DMA->data[slot][i]=src[i];
    return queue(slot,n);
}

static int reset(struct usb *u,struct worker *w) {
    CI(0x154) = 0;
    SETUP = SETUP;
    if (wait_reg(&PRIME,~0u,0) || flush(~0u)) return -1;
    usb_reset(u,w,high_speed());
    head(CTRL_OUT,64);
    head(CTRL_IN,64);
    CTRL(0) = 0x800080;
    CTRL(1) = CTRL(2) = 0;
    barrier();
    return 0;
}

static int configure_data(struct usb *u) {
    if (flush(mask(DATA_OUT)|mask(DATA_IN)|mask(NOTIFY))) return -1;
    CTRL(1) = CTRL(2) = 0;
    if (!u->configured) return 0;
    head(DATA_OUT,u->packet);
    head(DATA_IN,u->packet);
    head(NOTIFY,16);
    CTRL(1) = 0x00c800c8; // RX/TX bulk, reset toggles and enable
    CTRL(2) = 0x00cc0000;
    static const uint8_t carrier[] = {0xa1,0x20,0,0,0,0,2,0,3,0};
    if (send(NOTIFY,carrier,sizeof carrier)) return -1;
    return queue(DATA_OUT,u->packet);
}

enum stage { IDLE, LINE_OUT, READ_IN, STATUS_IN, STATUS_OUT };

static int setup(struct usb *u,enum stage *stage) {
    uint8_t s[8];
    SETUP = 1;
    for (unsigned tries=0;;tries++) {
        if (tries==16) return -1;
        CMD |= BIT(13);
        barrier();
        volatile uint8_t *src = (volatile uint8_t *)&DMA->qh[0][10];
        for (unsigned i=0;i<8;i++) s[i]=src[i];
        barrier();
        if (CMD&BIT(13)) break;
    }
    CMD &= ~BIT(13);
    if (flush(0x10001)) return -1;
    CTRL(0) = 0x800080;
    u->packet = high_speed() ? 512 : 64;
    int n = usb_setup(u,s);
    if (n==USB_STALL) { CTRL(0) |= 0x10001; *stage=IDLE; return 0; }
    if (n==USB_LINE) { *stage=LINE_OUT; return queue(CTRL_OUT,7); }
    if (!s[0] && s[1]==5) CI(0x154) = (u->address<<25)|BIT(24);
    if ((!s[0] && s[1]==9) || (s[0]==2 && s[1]==1)) {
        pixi_step(u->worker,13);
        if (configure_data(u)) return -1;
    }
    *stage = n ? READ_IN : STATUS_IN;
    return send(CTRL_IN,u->control,n);
}

static int next_packet(struct usb *u) {
    uint8_t packet[USB_MPS];
    int n = usb_transmit(u,packet);
    if (n<0) return queue(DATA_OUT,u->packet);
    return send(DATA_IN,packet,n);
}

static int poll_bus(struct worker *w, struct pixi_park *park
#ifdef RAM64_PANEL
                    ,struct panel_client *panel
#endif
                    ) {
    struct usb u;
    enum stage stage=IDLE;
    pixi_step(w,9);
    barrier();
    CI(0x158) = (uintptr_t)DMA;
    if (reset(&u,w)) return -1;
    CMD |= BIT(19)|BIT(25)|1;
    if (!(CMD&1)) return -1;
    pixi_step(w,10); // soft connected, waiting for host reset
    for (;;) {
#ifdef RAM64_PANEL
        unsigned controls=panel_poll(panel,u.configured);
        if (w->words) w->display_addr=(controls&SHOWING) ? 0 : (uintptr_t)park->frame;
        if (controls&RESTORE) {
            if (w->words) pixi_restore(park->frame);
            else pixi_park_screen(park->frame,park->status,1);
        }
#endif
        unsigned status = STATUS;
        if (status) STATUS = status;
        if (status&BIT(6)) {
            pixi_step(w,11);
            stage = IDLE;
            if (reset(&u,w)) return -1;
            continue;
        }
        if (SETUP&1) {
            if (!u.configured) pixi_step(w,12);
            if (setup(&u,&stage)) return -1;
            continue;
        }
        unsigned done = DONE;
        if (!done) {
#ifdef RAM64_PANEL
            if (!(controls&SHOWING))
#endif
            if (!w->words && stage==IDLE) pixi_park_poll(park);
            continue;
        }
        DONE = done;
        barrier();
        for (unsigned i=0;i<SLOTS;i++) {
            if (!(done&mask(i))) continue;
            unsigned token = DMA->td[i][1];
            if (token&0xe8) return -1;
            unsigned left = (token>>16)&0x7fff;
            if (i==CTRL_IN && stage==READ_IN) {
                stage=STATUS_OUT;
                if (queue(CTRL_OUT,0)) return -1;
            } else if (i==CTRL_OUT && stage==LINE_OUT) {
                if (left) { CTRL(0) |= 0x10001; stage=IDLE; continue; }
                for (unsigned j=0;j<7;j++) u.line[j]=DMA->data[i][j];
                stage=STATUS_IN;
                if (queue(CTRL_IN,0)) return -1;
            } else if (i<=CTRL_IN) {
                if (stage==STATUS_IN && u.configured && !w->words) {
                    // SET_CONFIGURATION status has completed. Bulk DMA can
                    // hold one packet, but no frame is consumed until ready.
                    pixi_park_end(park);
#ifdef RAM64_PANEL
                    panel->io.redraw=1;
#endif
                    w->display_addr=(uintptr_t)park->frame;
                    if (usb_activate(&u)!=1) return -1;
                }
                if (stage==STATUS_IN) pixi_step(w,u.configured ? 0 : 12);
                stage=IDLE;
            } else if (i==DATA_OUT || i==DATA_IN) {
                if (!w->words || !u.configured || w->state!=1) return -1;
                if (i==DATA_OUT) {
                    if (left>u.packet) return -1;
                    uint8_t packet[USB_MPS];
                    for (unsigned j=0;j<u.packet-left;j++) packet[j]=DMA->data[i][j];
                    usb_receive(&u,packet,u.packet-left);
                }
                if (next_packet(&u)) return -1;
            }
        }
    }
}

void usb_device(struct worker *w) {
    struct pixi_park park;
    pixi_park_begin(&park);
#ifdef RAM64_PANEL
    struct panel_client panel;
    panel_begin(&panel,w,park.frame);
#endif
    for (int attempt=0;attempt<3;attempt++) {
        if (start(w)) continue;
        volatile uint8_t *base = (volatile uint8_t *)DMA;
        for (unsigned i=0;i<sizeof *DMA;i++) base[i]=0;
#ifdef RAM64_PANEL
        poll_bus(w,&park,&panel);
#else
        poll_bus(w,&park);
#endif
        if (w->usb_step==0) pixi_step(w,14);
        CMD &= ~1u;
        delay(20000);
    }
    // A controller error must never become a charger-only compute boot.
    for (;;) {
#ifdef RAM64_PANEL
        unsigned controls=panel_poll(&panel,0);
        if (controls&RESTORE) {
            if (w->words) pixi_restore(park.frame);
            else pixi_park_screen(park.frame,park.status,1);
        }
        if (controls&SHOWING) continue;
#endif
        if (!w->words) pixi_park_poll(&park);
        else asm volatile("yield");
    }
}
