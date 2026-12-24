// Exercise the real J36 event loop without a board, a data cable or a host.
#include <assert.h>
#include <setjmp.h>
#include <string.h>
#include "usb.h"

static jmp_buf done;
static struct worker worker;
static struct usb *link;
static unsigned round_no, starts, phy_ok, checks, rescue, attached;
static unsigned quiet, idle_polls, idle_ticks;
static uint32_t ticks, clocks, scratch;
static uint8_t phy[128], mac8[256];
static uint16_t mac16[128];
static uint32_t *reg32(uintptr_t address) {
    if (address==0x10008048) { ticks+=quiet ? 1300 : 13000; return &ticks; }
    if (address==0x10003018) {
        if (clocks) phy_ok=0; // any further MAC access will assert
        return &clocks;
    }
    return &scratch;
}
static void reset(struct usb *u,struct worker *w,int speed) {
    link=u;
    usb_reset(u,w,speed);
    attached=ticks;
    if (rescue || quiet) u->configured=u->address=1;
}
#define J36_LINK_TEST
#define REG32(a) (*reg32(a))
#define PHY(a) (*(assert(phy_ok), &phy[a]))
#define MAC8(a) (*(assert(phy_ok), &mac8[a]))
#define MAC16(a) (*(assert(phy_ok), &mac16[(a)/2]))
#define IDLE_PAUSE() ((void)0)
#define POOL_BARRIER() ((void)0)
#define usb_reset reset
static int held_b(void) { return rescue; }
#include "../firmware/usb_mt6592.c"

void execute(struct worker *w) { (void)w; assert(0); }
int lk_rtc_ensure_power_hold(void) { ++checks; return 0; }
int lk_park_charger_checked(void) { return 1; }
static int supply_mv=4900;
static unsigned readings, weak_notice, recovered;
int lk_j36_charger_input_mv(void) { ++readings; return supply_mv; }
void j36_step(unsigned code) { assert(code!=10); if (code==18) ++weak_notice; }
void latch_diamond(void) {}
void j36_park_screen(void) {}
int usb_start_worker(struct worker *w) {
    assert(++starts==1);
    if (rescue || quiet) assert(ticks-attached>=6500000u);
    if (quiet) assert(recovered && ticks-recovered>=6500000u && weak_notice);
    if (rescue) { assert(!round_no); longjmp(done,1); }
    w->words=2*CHUNK;
    return 0;
}
void panel_begin(struct panel_client *p,struct worker *w,volatile uint8_t *fb) {
    (void)w; (void)fb;
    assert(!rescue);
    if (phy_ok && !link->configured) assert(ticks-attached>=26000000u);
    memset(p,0,sizeof *p);
}
unsigned panel_poll(struct panel_client *p,int configured) {
    mac8[10]=0; // emulate interrupt acknowledge
    mac16[1]=0;
    if (quiet) {
        assert(configured);
        if (!starts && ticks-attached>=12u*13000000u && !recovered) {
            assert(!worker.words && p->io.power_blocked && checks>=20);
            supply_mv=4900;
            recovered=ticks;
        }
        if (!starts || worker.state!=1) return 0;
        if (!idle_ticks) {
            idle_ticks=ticks;
            // Cross the 32-bit counter wrap after entering idle.
            ticks=UINT32_MAX-130000u;
            return 0;
        }
        if (++idle_polls==1001) {
            // 1 ms between idle passes. A wrap must not resume busy polling.
            assert(ticks-(UINT32_MAX-130000u)>=13000000u);
            assert(starts==1 && checks>=3);
            idle_ticks=ticks; // baseline is the last scheduled poll
            mac8[10]=1; mac16[1]=2;
            return PREFER_WIFI;
        } else if (idle_polls==1002) {
            assert(p->io.power_blocked);
            mac8[10]=2;
            return PREFER_WIFI;
        } else if (idle_polls==1003) {
            assert(p->io.power_blocked && starts==1); // just resumed
            return PREFER_WIFI;
        } else if (idle_polls==1004) {
            // Resume was serviced at once. Unrelated cable traffic did not
            // restart continuous polling during the Wi-Fi session.
            assert(ticks-idle_ticks>=13000u);
            longjmp(done,1);
        }
        return 0;
    }
    switch (round_no++) {
    case 0:
        assert(!configured && !starts); // no saved profile
        return 0;
    case 1:
        assert(!configured && !starts);
        return PREFER_WIFI; // activate compute before DHCP, without a host
    case 2:
        assert(starts==1 && p->io.redraw && p->io.power_blocked && worker.cleared==CHUNK);
        return PREFER_WIFI;
    case 3:
        assert(!configured && !p->io.power_blocked && worker.state==1);
        if (!phy_ok) longjmp(done,1); // even a failed PHY left Wi-Fi available
        link->address=1;
        link->configured=1;
        link->remaining=32;
        return PREFER_WIFI;
    case 4:
        assert(configured && link->remaining==32); // no bulk while on Wi-Fi
        mac8[10]=1; mac16[1]=2; // a TX completion latched alongside suspend
        return PREFER_WIFI;
    case 5:
        assert(p->io.power_blocked && configured);
        mac8[10]=2;
        return PREFER_WIFI;
    case 6:
        assert(p->io.power_blocked && configured && link->remaining==32);
        return 0; // select USB, dropping the stale transfer
    case 7:
        assert(configured && !link->remaining && worker.state==1);
        link->rx=8;
        return PREFER_WIFI;
    case 8:
        assert(configured && !link->rx && (POWER&0x40) && worker.state==1);
        RXCSR=1; // stale bulk OUT must be drained, never executed
        return PREFER_WIFI;
    case 9:
        assert(configured && (POWER&0x40) && RXCSR==16 && !link->rx);
        return 0;
    case 10:
        assert(configured && (POWER&0x40) && worker.state==1 && starts==1);
        link->rx=12;
        clocks=3u<<17;
        return 0;
    case 11:
        assert(!configured && !link->rx && p->io.power_blocked);
        ticks+=13000000;
        return 0;
    case 12:
        assert(p->io.power_blocked && checks>=2 && worker.state==1);
        clocks=0;
        phy_ok=1;
        return 0;
    case 13:
        assert(!configured && (POWER&0x40) && !link->rx && starts==1);
        link->configured=1;
        mac8[10]=0x20;
        return 0;
    default:
        assert(!configured && starts==1 && worker.state==1);
        longjmp(done,1);
    }
}
int main(void) {
    struct j36_startup ramp={0};
    uint32_t t=UINT32_MAX-1000000;
    struct otg_supply supply={0};
    const uint32_t period=1625000u;
    assert(!otg_ready(&supply,t,0) && !readings);
    for (unsigned i=0;i<4;i++) {
        assert(!otg_ready(&supply,t+i*period,1));
        assert(!otg_ready(&supply,t+i*period+period-1,1));
    }
    assert(readings==4);
    supply_mv=4599;
    assert(!otg_ready(&supply,t+4*period,1));
    supply_mv=4600;
    for (unsigned i=5;i<9;i++) assert(!otg_ready(&supply,t+i*period,1));
    assert(otg_ready(&supply,t+9*period,1));
    supply_mv=4400;
    assert(otg_ready(&supply,t+10*period,1));
    supply_mv=4399;
    assert(!otg_ready(&supply,t+11*period,1));
    supply_mv=-1;
    assert(!otg_ready(&supply,t+12*period,1));
    supply_mv=4900;
    for (unsigned i=13;i<17;i++) assert(!otg_ready(&supply,t+i*period,1));
    assert(!otg_ready(&supply,t+17*period,0)); // suspend cancels qualification
    assert(!otg_ready(&supply,t+18*period,1) && supply.good==1);
    assert(!link_ready(&ramp,t,1,0));
    assert(!link_ready(&ramp,t+4000000u,0,0)); // disconnect
    assert(!link_ready(&ramp,t+6500000u,1,0));
    assert(!link_ready(&ramp,t+13000000u,1,1)); // suspend
    assert(!link_ready(&ramp,t+13000001u,1,0));
    assert(!link_ready(&ramp,t+19500000u,1,0));
    assert(link_ready(&ramp,t+19500001u,1,0));
    assert(link_ready(&ramp,t+13000001u,1,0)); // latched across wrap
    assert(!link_ready(&ramp,t+19500002u,1,1));
    assert(!link_ready(&ramp,t+19500003u,1,0));
    assert(link_ready(&ramp,t+26000003u,1,0));
    for (phy_ok=0;phy_ok<2;++phy_ok) {
        memset(&worker,0,sizeof worker);
        ticks=6500000;
        clocks=phy_ok ? 0 : 3u<<17;
        round_no=starts=checks=0;
        if (!setjmp(done)) { usb_device(&worker); assert(0); }
        assert(checks && starts==1);
    }
    // An already-held B must bypass even the first access to the panel.
    memset(&worker,0,sizeof worker);
    memset(mac8,0,sizeof mac8);
    memset(mac16,0,sizeof mac16);
    starts=round_no=0;
    phy_ok=rescue=1;
    if (!setjmp(done)) { usb_device(&worker); assert(0); }
    assert(starts==1 && !round_no);
    memset(&worker,0,sizeof worker);
    memset(mac8,0,sizeof mac8);
    starts=rescue=checks=0;
    supply_mv=4500;
    quiet=1;
    if (!setjmp(done)) { usb_device(&worker); assert(0); }
    assert(idle_polls==1004);
}
