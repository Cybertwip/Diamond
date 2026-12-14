// SPDX-License-Identifier: GPL-2.0-only
// 9006W charger-only cold boot. Run from the boot stack before touching the
// worker, extra cores or USB PHY. There is deliberately no PMIC write path.
#include "pixi_park.h"

static int same(const uint8_t *p, unsigned len, const char *s) {
    for (unsigned i=0; i<len; ++i)
        if (!s[i] || p[i]!=(uint8_t)s[i]) return 0;
    return !s[len];
}

static int charger_args(const uint8_t *args, unsigned len) {
    if (!len || len>4096 || args[len-1]) return 0;
    for (unsigned i=0; i<len && args[i];) {
        if (args[i]==' ' || args[i]=='\t') { ++i; continue; }
        unsigned start=i;
        while (i<len && args[i] && args[i]!=' ' && args[i]!='\t') ++i;
        if (same(args+start,i-start,"androidboot.mode=charger") ||
            same(args+start,i-start,"androidboot.mode=chargerlogo") ||
            same(args+start,i-start,"androidboot.mode=charging")) return 1;
    }
    return 0;
}

static uint32_t be32(const uint8_t *p) {
    return ((uint32_t)p[0]<<24) | (p[1]<<16) | (p[2]<<8) | p[3];
}

// Read exactly /chosen/bootargs in the live FDT. Never scan arbitrary DRAM
// for strings, or confuse the boot.img template with aboot's amended copy.
static int charger_fdt(const uint8_t *p, unsigned available) {
    if (available<40 || be32(p)!=0xd00dfeed) return 0;
    unsigned size=be32(p+4), pos=be32(p+8), names=be32(p+12);
    unsigned name_size=be32(p+32), structure=be32(p+36);
    if (size>available || size>0x40000 || be32(p+20)<17 ||
        pos<40 || (pos&3) || pos>size || structure>size-pos ||
        names<pos+structure || names>size || name_size>size-names) return 0;
    unsigned end=pos+structure, depth=0;
    int chosen=0;
    while (pos<=end && end-pos>=4) {
        unsigned token=be32(p+pos);
        pos+=4;
        if (token==1) {
            unsigned start=pos;
            while (pos<end && p[pos]) ++pos;
            if (pos==end || (!depth && pos!=start)) return 0;
            if (++depth==2) chosen=same(p+start,pos-start,"chosen");
            pos=(pos+4)&~3u;
        } else if (token==2) {
            if (!depth || --depth==0) return 0;
        } else if (token==3) {
            if (!depth || end-pos<8) return 0;
            unsigned len=be32(p+pos), off=be32(p+pos+4);
            pos+=8;
            if (len>end-pos || off>=name_size) return 0;
            if (depth==2 && chosen && name_size-off>=9 &&
                !p[names+off+8] && same(p+names+off,8,"bootargs"))
                return charger_args(p+pos,len);
            pos+=(len+3)&~3u;
        } else if (token!=4) return 0;
    }
    return 0;
}

// APPS EE 0, SID 0, v2/v3 SPMI arbiter. The 9006W DT gives the observer
// window 4 MiB. Resolve APIDs from the hardware mapping, never guess them.
#define CORE 0x0200f000u
#define OBS  0x02c00000u
#define VOL_UP 0x0106b004u
#if !__STDC_HOSTED__
#define REG(addr) (*(volatile uint32_t *)(uintptr_t)(addr))
static void sync_io(void) { asm volatile("dsb sy" ::: "memory"); }
static uint32_t ticks(void) {
    uint32_t lo,hi;
    asm volatile("mrrc p15,1,%0,%1,c14":"=r"(lo),"=r"(hi));
    return lo;
}
static unsigned timer_control(void) {
    unsigned value;
    asm volatile("mrc p15,0,%0,c14,c1,0":"=r"(value));
    return value;
}
static void set_timer_control(unsigned value) {
    asm volatile("mcr p15,0,%0,c14,c1,0; isb"::"r"(value):"memory");
}
static void wait_for_sample(int stream) {
    uint32_t start=ticks();
    // MSM8916's 19.2 MHz counter. EVNTI=15 wakes WFE every 3.4 ms.
    // Leave the GIC and all interrupt handlers untouched.
    do {
        if (stream) asm volatile("wfe" ::: "memory");
        else asm volatile("yield");
    } while (ticks()-start<1920000);
}
#endif

static uintptr_t observer(unsigned peripheral) {
    for (unsigned apid=0; apid<128; ++apid)
        if (((REG(CORE+0x800+4*apid)>>8)&0xfff)==peripheral)
            return OBS+0x8000*apid;
    return 0;
}

static int sample(uintptr_t channel, unsigned offset) {
    if (!channel) return -1;
    // EXT_READL, one byte. Only the observer command port is writable.
    REG(channel)=(1u<<27) | (offset<<4);
    sync_io();
    for (unsigned i=0; i<4096; ++i) {
        unsigned status=REG(channel+8);
        if (status&14) return -1;
        if (status&1) {
            sync_io();
            return REG(channel+0x18)&255;
        }
    }
    return -1;
}

struct inputs { uintptr_t pon, usb, battery, charger; };

static struct inputs inputs(void) {
    unsigned version=REG(CORE);
    if (version<0x20010000 || version>=0x50000000) return (struct inputs){0};
    return (struct inputs){observer(8),observer(0x13),observer(0x12),observer(0x10)};
}

static int cable_wake(struct inputs in) {
    int reason=sample(in.pon,8);
    // USB insertion or sudden loss of power with USB still present.
    // Never reinterpret a power-key press or software reboot as insertion.
    if (reason!=0x10 && reason!=0x02 && reason!=0x12) return 0;
    int usb=sample(in.usb,0x10);
    return usb>=0 && (usb&2);
}

static enum park_status power_state(struct inputs in) {
    int usb=sample(in.usb,0x10);
    if (usb<0) return PARK_UNKNOWN;
    if (!(usb&2)) return PARK_DISCONNECTED;
    // Same real-time bits as the board's pm8916-diamond-monitor.c.
    // VBUS or a programmed charger enable alone cannot prove charging.
    int present=sample(in.battery,8), status=sample(in.charger,0x10);
    if (present>=0 && (present&128) && status>=0 && (status&32))
        return PARK_CHARGING;
    return PARK_USB;
}

struct key { unsigned released, down; };
static int start_key(struct key *k, int pressed) {
    if (pressed<0) { k->released=k->down=0; return 0; }
    if (pressed) {
        if (k->released && k->down<11) ++k->down;
        return 0;
    }
    int start=k->down==11;
    k->released=1;
    k->down=0;
    return start;
}

static void parked(struct inputs in) {
    volatile uint8_t *frame=pixi_frame();
    struct key power={0}, volume={0};
    unsigned saved=timer_control(), events=(saved&~0xfcu)|0xf4u;
    set_timer_control(events);
    int stream=(timer_control()&0xfc)==0xf4;
    int first=1;
    enum park_status previous=PARK_UNKNOWN;
    for (unsigned count=0;; ++count) {
        if (count%20==0) {
            enum park_status status=power_state(in);
            if (frame && (first || status!=previous))
                pixi_park_screen(frame,status,first);
            previous=status;
            first=0;
        }
        int key=sample(in.pon,0x10);
        if (start_key(&power,key<0 ? -1 : key&1) ||
            start_key(&volume,!(REG(VOL_UP)&1))) break;
        wait_for_sample(stream);
    }
    set_timer_control(saved);
    if (frame) pixi_restore(frame);
}

void pixi_park(uintptr_t tags) {
    // Only the 9006W cold entry calls this. Limit FDT reads to low DRAM.
    struct inputs in=inputs();
    int charger=tags>=0x80000000u && tags<0x83000000u && !(tags&3) &&
        charger_fdt((const uint8_t *)tags,0x83000000u-tags);
    if (charger || cable_wake(in)) parked(in);
}
