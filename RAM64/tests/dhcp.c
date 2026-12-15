// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
// In-memory access point for the real lwIP, Ethernet, DHCP and discovery path.
// No sockets, host interfaces or hardware are used by this test.
#include "panel.h"
#include "protocol.h"
#include "lwip/prot/dhcp.h"

#if __STDC_HOSTED__
#include <assert.h>
#else
// Run the same packets through a strict-alignment Cortex-A7 guest.
asm(".arm\n.text\n.global _start\n"
    "_start:\n"
    "cpsid if\n"
    "ldr sp, =0x41800000\n"
    "ldr r0, =vectors\n"
    "mcr p15,0,r0,c12,c0,0\n"
    "mrc p15,0,r0,c1,c0,0\n"
    "orr r0,r0,#2\n"
    "mcr p15,0,r0,c1,c0,0\n"
    "isb\n"
    "bl main\n"
    "b finish\n"
    ".balign 32\n"
    "vectors:\n"
    ".rept 8\n b fault\n .endr\n"
    "fault:\n"
    "ldr sp, =0x41800000\n"
    "mov r0,#255\n"
    "b finish\n");
__attribute__((noreturn)) void finish(unsigned status) {
    unsigned args[]={0x20026,status};
    register unsigned operation asm("r0")=0x20;
    register unsigned *parameters asm("r1")=args;
    asm volatile("svc #0x123456" : "+r"(operation) : "r"(parameters) : "memory");
    for (;;) {}
}
#define assert(c) do { if (!(c)) finish(__LINE__); } while (0)
#endif

static struct controls control={.cores=8};
struct controls *host=&control;
uint32_t now_ms=0xffffe000u; // cross the timer wrap during the first timeout
uint32_t ticks_ms(void) { return now_ms; }
uint64_t mt6592_timer_microseconds(void) { return (uint64_t)now_ms*1000; }
int ws_greeted(void) { return 0; }
int ws_begin(const char *addr,unsigned port) { (void)addr; (void)port; return 1; }
int ws_receive(const uint8_t *bytes,unsigned size) { (void)bytes; (void)size; return 1; }
unsigned beacon(const char *data,unsigned n) { (void)data; (void)n; return 0; }

static const uint8_t mac[]={2,3,4,5,6,7}, router[]={2,7,6,5,4,3};
static const uint8_t offer[]={192,168,1,42}, server[]={192,168,1,1};
enum { ETHER=14, IP=20, UDP=8, OFFSET=ETHER+IP+UDP, BOOTP=300 };
static uint8_t queued[OFFSET+BOOTP],request[BOOTP];
static unsigned waiting, discovers, requests, probes, queries;
static unsigned get16(const uint8_t *p) { return (unsigned)p[0]*256+p[1]; }
static void put16(uint8_t *p,unsigned value) { p[0]=value>>8; p[1]=value; }

void mt6592_wifi_hif_get_mac(uint8_t out[6]) { memcpy(out,mac,6); }
int mt6592_wifi_hif_net_poll_rx(void *dst,uint32_t size) {
    if (!waiting) return 0;
    assert(size>=sizeof queued);
    memcpy(dst,queued,sizeof queued);
    waiting=0;
    return sizeof queued;
}
int mt6592_wifi_hif_net_send(const void *src,uint32_t len) {
    const uint8_t *p=src;
    assert(len>=ETHER && !memcmp(p+6,mac,6));
    if (get16(p+12)==0x0806) { probes++; return len; }
    assert(get16(p+12)==0x0800 && len>=OFFSET && p[23]==17);
    if (get16(p+36)==5353) {
        assert(!memcmp(p+26,offer,4));
        queries++;
    } else {
        assert(get16(p+34)==68 && get16(p+36)==67 && len>=OFFSET+243);
        memcpy(request,p+OFFSET,len-OFFSET<BOOTP ? len-OFFSET : BOOTP);
        assert(request[0]==1 && !memcmp(request+28,mac,6) && request[240]==53);
        if (request[242]==DHCP_DISCOVER) discovers++;
        if (request[242]==DHCP_REQUEST) requests++;
    }
    return len;
}

static void reply(unsigned type,int correct) {
    assert(!waiting);
    memset(queued,0,sizeof queued);
    unsigned broadcast=get16(request+10);
    if (broadcast) memset(queued,255,6);
    else memcpy(queued,mac,6);
    memcpy(queued+6,router,6);
    put16(queued+12,0x0800);
    uint8_t *ip=queued+ETHER,*udp=ip+IP,*msg=udp+UDP;
    ip[0]=0x45; ip[8]=64; ip[9]=17;
    put16(ip+2,IP+UDP+BOOTP);
    memcpy(ip+12,server,4);
    if (broadcast) memset(ip+16,255,4);
    else memcpy(ip+16,offer,4);
    unsigned sum=0;
    for (unsigned i=0;i<IP;i+=2) sum+=get16(ip+i);
    while (sum>>16) sum=(sum&65535)+(sum>>16);
    put16(ip+10,~sum);
    put16(udp,67); put16(udp+2,68); put16(udp+4,UDP+BOOTP);
    msg[0]=2; msg[1]=1; msg[2]=6;
    memcpy(msg+4,request+4,4);
    if (!correct) msg[4]^=1;
    memcpy(msg+16,offer,4); memcpy(msg+20,server,4); memcpy(msg+28,mac,6);
    const uint8_t options[]={99,130,83,99,53,1,type,54,4,192,168,1,1,
        51,4,0,0,14,16,1,4,255,255,255,0,3,4,192,168,1,1,255};
    memcpy(msg+236,options,sizeof options);
    waiting=1;
    network_poll(1);
}
static void advance(unsigned ms) {
    while (ms) { now_ms+=100; network_poll(1); ms-=100; }
}
static void bind_lease(unsigned flags) {
    unsigned before=requests, before_queries=queries, before_probes=probes;
    assert(request[242]==DHCP_DISCOVER && get16(request+10)==flags);
    reply(DHCP_OFFER,0);
    assert(requests==before && !network_ready());
    reply(DHCP_OFFER,1);
    assert(requests==before+1 && request[242]==DHCP_REQUEST && get16(request+10)==flags);
    reply(DHCP_ACK,0);
    assert(!network_ready() && queries==before_queries);
    reply(DHCP_ACK,1);
    advance(11000); // lwIP checks for conflicts before using the address
    assert(network_ready() && !network_dhcp_delayed() && !network_dhcp_expired());
    assert(probes>before_probes && queries>before_queries);
    network_poll(0);
    assert(!network_ready() && !network_dhcp_attempt());
}
int main(void) {
    network_poll(1);
    assert(discovers==1 && !network_ready() && network_dhcp_attempt()==1);
    uint8_t old_xid[4]; memcpy(old_xid,request+4,4);
    advance(20000);
    assert(discovers>1 && !queries && network_dhcp_attempt()==2 && network_dhcp_delayed());
    assert(memcmp(old_xid,request+4,4));
    bind_lease(0x8000);
    network_poll(1);
    advance(19900);
    bind_lease(0); // late unicast ACK must survive the deadline
    network_poll(1);
    advance(59900);
    assert(!network_dhcp_expired() && network_dhcp_attempt()==3);
    advance(100);
    assert(network_dhcp_expired() && !network_ready());
    network_poll(0);
    assert(!network_dhcp_delayed() && !network_dhcp_expired());
    return 0;
}
