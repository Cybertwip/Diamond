// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
// Hosted endpoint harness. Use the production CDC and frame handlers.
#include <assert.h>
#include <string.h>
#include <unistd.h>
#include "usb.h"
#include "power.h"
#ifdef RAM64_SMP
#include "smp.h"
void smp_compute(struct worker *w,const struct tile *tile) { compute_rows(w,tile,0); }
#endif

static struct worker worker;
static struct usb u;

#if BOARD == 1
static int kicks, checks;
void lk_park_charger_service(void) { kicks++; }
#ifdef RAM64_POWER_STATS
int lk_park_charger_checked(void) {
    ++kicks;
    return kicks == 2 ? -1 : kicks == 3 ? 0 : kicks == 4 ? 2 : 1;
}
#endif
int lk_rtc_ensure_power_hold(void) { return ++checks == 1 ? -1 : 0; }
static void test_service(void) {
    service_power(&worker); // before handoff: no MMIO and no service
    assert(kicks==0);
    uint32_t start=UINT32_MAX-5000000u;
    worker.charger_ticks=start;
#ifdef RAM64_POWER_STATS
    service_at(&worker,start+6499999u);
    assert(!kicks);
    service_at(&worker,start+6500000u);
    assert(worker.power_errors==1 && worker.power_retry);
    service_at(&worker,start+7799999u);
    assert(kicks==1);
    service_at(&worker,start+7800000u);
    assert(worker.power_errors==2 && worker.power_retry);
    service_at(&worker,start+9100000u);
    assert(worker.power_skipped==1 && worker.power_no_input==1 && worker.power_retry);
    service_at(&worker,start+10400000u);
    assert(worker.power_checks==4 && !worker.power_retry); // disabled, no error
    // Simulate an hour without any math or USB frames, including counter wrap.
    for (unsigned i=1; i<=7200; ++i)
        service_at(&worker,start+10400000u+i*6500000u);
    assert(worker.power_checks==7204 && checks==7204 && kicks==7204);
    assert(worker.power_skipped==2 && worker.power_no_input==1 && !worker.power_retry);
#else
    service_at(&worker,start+12999999u);
    assert(kicks==0);
    service_at(&worker,start+13000000u);
    service_at(&worker,start+13000001u);
    assert(kicks==1 && checks==1 && worker.hold_status==-1);
    service_at(&worker,start+26000000u);
    assert(kicks==2 && checks==2 && !worker.hold_status);
#endif

    int before=kicks;
    struct j36_clock_guard clock={worker.charger_ticks,0};
    for (unsigned i=0; i<100000; ++i)
        j36_poll_power(&worker,&clock,worker.charger_ticks);
    assert(kicks==before+1 && clock.stalled==0);
    j36_poll_power(&worker,&clock,worker.charger_ticks+1);
    assert(kicks==before+1 && clock.stalled==0);

    // Poison one extra word to verify a short final chunk cannot erase a
    // neighbouring allocation, and that the startup result is preserved.
    worker.words=2*CHUNK+7;
    for (unsigned i=0;i<=worker.words;i++) worker.ram[i]=42;
    assert(!j36_clear_next(&worker) && worker.cleared==CHUNK);
    assert(worker.ram[CHUNK]==42);
    worker.ram[0]=19;
    assert(!j36_clear_next(&worker) && worker.cleared==2*CHUNK);
    assert(j36_clear_next(&worker) && worker.cleared==worker.words);
    assert(j36_clear_next(&worker) && worker.ram[0]==19);
    for (unsigned i=1;i<worker.words;i++) assert(worker.ram[i]==0);
    assert(worker.ram[worker.words]==42);
}
#endif

static int setup(unsigned request, unsigned value, unsigned index, unsigned length) {
    const uint8_t s[] = {request>>8,request,value,value>>8,index,index>>8,length,length>>8};
    return usb_setup(&u,s);
}

#if BOARD == 1 || BOARD == 2
static int starts;
int usb_start_worker(struct worker *w) {
    ++starts;
    w->words=WORDS;
    return 0;
}

static void test_park(void) {
    worker.words=0;
    for (unsigned speed=0; speed<2; ++speed) {
        usb_reset(&u,&worker,speed);
        for (unsigned i=0;i<1000;++i) assert(!usb_activate(&u));
        assert(setup(0x0009,1,0,0)==USB_STALL && !usb_activate(&u));
        assert(setup(0x8006,0x100,0,8)==8 && !usb_activate(&u));
        assert(!setup(0x0005,3,0,0) && !usb_activate(&u));
        assert(!setup(0x0009,0,0,0) && !usb_activate(&u));
        assert(starts==(int)speed);
        assert(!setup(0x0009,1,0,0) && usb_activate(&u)==1);
        assert(usb_activate(&u)==1 && starts==1);
    }
}
#endif

static void enumerate(unsigned high) {
    usb_reset(&u,&worker,high);
    const uint8_t *p = u.control;
    assert(!u.address && !u.configured && !u.rx && !u.remaining && !u.zlp);
    assert(usb_receive(&u,p,1)<0);
    assert(setup(0x8006,0x100,0,8)==8 && p[7]==64);
    assert(setup(0x0005,9,0,0)==0 && u.address==9);
    assert(setup(0x8006,0x100,0,64)==18 && p[8]==9 && p[9]==0x12);
    assert(p[10]==BOARD && p[11]==0 && !p[16]);
    assert(setup(0x8006,0x600,0,10)==10);
    assert(setup(0x8006,0x302,0x409,255)==12);
    assert(!memcmp(p+2,"R\0A\0M\0" "6\0" "4\0",10));
    assert(setup(0x8006,0x303,0x409,255)==USB_STALL);
    assert(setup(0x8006,0x200,0,9)==9 && p[2]==75);
    assert(p[7]==(BOARD==1 ? 0x80 : 0xc0) && p[8]==(BOARD==1 ? 250 : 1));
    assert(setup(0x8000,0,0,2)==2 && p[0]==(BOARD!=1));
    for (unsigned other=0;other<=1;other++) {
        unsigned kind=other ? 7 : 2;
        assert(setup(0x8006,kind<<8,0,255)==75 && p[1]==kind);
        unsigned mps=(high!=other) ? 512 : 64;
        assert(p[63]==1 && p[70]==0x81);
        assert(p[65]+256u*p[66]==mps && p[72]+256u*p[73]==mps);
    }
    assert(setup(0x0009,2,0,0)==USB_STALL);
    assert(setup(0x0009,1,0,0)==0 && u.configured);
    assert(setup(0x2120,0,0,6)==USB_STALL);
    assert(setup(0x2120,0,0,7)==USB_LINE);
    const uint8_t line[]={0x80,0x25,0,0,0,0,8};
    assert(usb_line(&u,line,6)==USB_STALL);
    assert(usb_line(&u,line,7)==0 && setup(0xa121,0,0,7)==7 && !memcmp(p,line,7));
    assert(setup(0x2122,3,0,0)==0 && u.lines==3);
}

static void test_packets(void) {
    enumerate(0);
    const uint8_t partial[]={'x','R','R','6','M','1',0};
    assert(usb_receive(&u,partial,sizeof partial)==0 && u.rx==5);
    assert(!setup(0x0201,0,0x81,0) && !u.rx);
    struct header h={.magic=MAGIC,.count=CHUNK+1};
    assert(usb_receive(&u,(uint8_t *)&h,sizeof h)<0 && !u.rx);
    h.count=0;
    const uint8_t *bytes=(uint8_t *)&h;
    for (unsigned i=0;i<sizeof h;i++)
        assert(usb_receive(&u,bytes+i,1)==(i==sizeof h-1));
    assert(worker.frame.h.a==BAD_CRC && usb_receive(&u,bytes,1)<0);
    uint8_t data[USB_MPS];
    assert(usb_transmit(&u,data)==(int)sizeof h && usb_transmit(&u,data)<0);
    assert(usb_receive(&u,partial,sizeof partial)==0);
    assert(!setup(0x0009,0,0,0) && !u.rx && !u.configured);
    enumerate(1);
    assert(usb_receive(&u,partial,sizeof partial)==0);
}

int main(int argc,char **argv) {
#if BOARD == 1
    test_service();
#endif
#if BOARD == 1 || BOARD == 2
    test_park();
#endif
    configure(&worker,NULL);
#ifdef RAM64_SMP
    worker.cores=worker.smp_online=1; // hosted power and HELLO tests
#endif
    test_packets();
    enumerate(argc==2 && !strcmp(argv[1],"hs"));
    uint8_t data[USB_MPS];
    for (;;) {
        ssize_t n=read(0,data,u.packet);
        if (n<=0) return n<0;
        if (usb_receive(&u,data,n)!=1) continue;
        unsigned size=u.remaining, sent=0, zero=0;
        while ((n=usb_transmit(&u,data))>=0) {
            if (!n) zero++;
            sent+=n;
            for (ssize_t i=0;i<n;) {
                ssize_t wrote=write(1,data+i,n-i);
                assert(wrote>0);
                i+=wrote;
            }
        }
        assert(sent==size && zero==(size%u.packet==0));
    }
}
