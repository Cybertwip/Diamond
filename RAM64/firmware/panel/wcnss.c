// SPDX-License-Identifier: GPL-2.0-only
// MSM8916 Pronto handoff, based on Qualcomm's SMEM and SMD layouts in
// drivers/soc/qcom/smem.c and drivers/rpmsg/qcom_smd.c. Only take a new
// WCNSS_CTRL endpoint if a running Pronto already advertises it.
#include "wcnss.h"

enum { SMEM_SIZE=0x100000, TOC=208, ITEMS=512, TABLE_END=TOC+16*ITEMS };
struct smem_region { const volatile uint32_t *words; unsigned bound; };
struct endpoint { unsigned info,fifo,half,ring,desc,data; };
static const volatile uint32_t *item(struct smem_region region,unsigned id,unsigned *length) {
    if (id>=ITEMS) return 0;
    const volatile uint32_t *e=region.words+TOC/4+4*id;
    if (e[0]!=1) return 0;
    unsigned off=e[1], size=e[2];
    if ((e[3]&~3u) || off<TABLE_END || (off&3) || off>=region.bound ||
        !size || size>region.bound-off) return 0;
    *length=size;
    return region.words+off/4;
}
static int named(const volatile uint32_t *name,const char *expected) {
    for (unsigned i=0;i<20;i++) {
        unsigned c=(name[i/4]>>(8*(i%4)))&255;
        if (c!=(unsigned char)expected[i]) return 0;
        if (!c) return 1;
    }
    return 0;
}
static enum wcnss_channel channel(struct smem_region region,unsigned info,unsigned fifo,
                                  struct endpoint *ep) {
    unsigned size=0,bytes=0;
    const volatile uint32_t *p=item(region,info,&size);
    const volatile uint32_t *q=item(region,fifo,&bytes);
    if (!p || (size!=40 && size!=88) || !q ||
        bytes<64 || (bytes&(bytes-1))) return WCNSS_INVALID;
    unsigned half=size/8;
    for (unsigned i=half;i<=half*2;i+=half)
        if (p[i-2]>=bytes/2 || p[i-1]>=bytes/2) return WCNSS_INVALID;
    unsigned remote=p[half];
    if (p[0]>6 || remote>6) return WCNSS_INVALID;
    if (ep) *ep=(struct endpoint){info,fifo,half,bytes/2,
                                   (unsigned)(p-region.words),(unsigned)(q-region.words)};
    return remote==1 || remote==2 ? WCNSS_OPEN : WCNSS_CLOSED;
}
static struct wcnss_status scan(const volatile uint32_t *smem,struct endpoint *ctrl) {
    struct wcnss_status result={0};
    if ((smem[16+7]>>16)!=11 || smem[48]!=1 || smem[51]) return result;
    struct smem_region region={smem,smem[49]};
    if (region.bound<TABLE_END || region.bound>SMEM_SIZE || smem[50]>SMEM_SIZE-region.bound)
        return result;
    result.smem=1;
    static const unsigned base[][3]={{13,14,338},{266,138,202}};
    for (unsigned t=0;t<2;t++) {
        unsigned size=0;
        const volatile uint32_t *table=item(region,base[t][0],&size);
        if (!table || size!=64*32) continue;
        for (unsigned i=0;i<64;i++) {
            const volatile uint32_t *entry=table+8*i;
            if (!entry[7] || (entry[6]&0x3ff)!=0x206) continue;
            enum wcnss_channel *out;
            if (named(entry,"WCNSS_CTRL")) out=&result.ctrl;
            else if (named(entry,"WLAN_CTRL")) out=&result.wlan;
            else continue;
            unsigned id=entry[5];
            *out=(*out!=WCNSS_ABSENT || id>=64) ? WCNSS_INVALID :
                channel(region,base[t][1]+id,base[t][2]+id,out==&result.ctrl ? ctrl : 0);
        }
    }
    return result;
}
struct wcnss_status wcnss_probe(const volatile uint32_t *smem) { return scan(smem,0); }

// Qualcomm packet SMD. Each direction has a 20-byte or 44-byte descriptor,
// then its own half of the FIFO. The producer owns head, consumer owns tail.
enum { DSR,CTS,CD,RI,HEAD,TAIL,STATE,BLOCK };
enum { VERSION_REQ=0x01000000, VERSION_RESP, NV_REQ, NV_RESP, CBC=0x0100000c };
static struct {
    struct endpoint ep;
    volatile uint32_t *base,*mailbox,*tx,*rx,*fifo;
    enum wcnss_step step;
    enum nv_status nv;
    unsigned sequence,sectors,local;
    uint32_t since,checked,fragment[NV_FRAGMENT/4];
} radio;

static void barrier(void) {
#if !__STDC_HOSTED__
    __asm__ volatile("dmb sy" ::: "memory");
#endif
}
static void signal_pronto(void) {
    barrier();
    *radio.mailbox=1u<<17; // msm8916.dtsi, Pronto mboxes = <&apcs 17>
}
static void flag(volatile uint32_t *p,unsigned index,unsigned value) {
    if (radio.ep.half==11) p[index+1]=value;
    else ((volatile uint8_t *)(p+1))[index]=value;
}
static void state(unsigned value) {
    flag(radio.tx,DSR,value==2);
    flag(radio.tx,CTS,value==2);
    flag(radio.tx,CD,value==2);
    barrier();
    radio.tx[0]=radio.local=value;
    flag(radio.tx,STATE,1);
    signal_pronto();
}
// A TOC entry can be valid in isolation but alias a different service.
static int exclusive(unsigned id) {
    const volatile uint32_t *toc=radio.base+TOC/4;
    unsigned start=toc[4*id+1],end=start+toc[4*id+2];
    for (unsigned i=0;i<ITEMS;i++) {
        const volatile uint32_t *e=toc+4*i;
        if (i==id || !e[0] || (e[3]&~3u)) continue;
        unsigned off=e[1];
        if (off<end && (off>=start || e[2]>start-off)) return 0;
    }
    return 1;
}
static int live(void) {
    struct endpoint ep={0};
    struct wcnss_status s=scan(radio.base,&ep);
    if (s.ctrl!=WCNSS_OPEN || ep.info!=radio.ep.info || ep.fifo!=radio.ep.fifo ||
        ep.ring!=radio.ep.ring || ep.half!=radio.ep.half) return 0;
    return ep.desc==radio.ep.desc && ep.data==radio.ep.data &&
           radio.tx[0]==radio.local && exclusive(ep.info) && exclusive(ep.fifo);
}
static enum wcnss_step advance(enum wcnss_step step,uint32_t now) {
    radio.since=now;
    return radio.step=step;
}
static enum wcnss_step finish(enum wcnss_step step) {
    if (live()) state(0);
    return radio.step=step;
}
static int running(void) { return radio.step>=WC_OPENING && radio.step<=WC_CBC; }
enum wcnss_step wcnss_begin(volatile uint32_t *smem,volatile uint32_t *mailbox,
                            enum nv_status nv,uint32_t now) {
    if (running() || (radio.step==WC_CALIBRATED && live())) return radio.step;
    struct endpoint ep={0};
    struct wcnss_status status=scan(smem,&ep);
    if (status.ctrl!=WCNSS_OPEN) return radio.step=WC_IDLE;
    // Avoid disrupting a previous owner or reloading an active HAL.
    if (!mailbox || status.wlan==WCNSS_OPEN || status.wlan==WCNSS_INVALID ||
        ep.ring<=NV_FRAGMENT+36) return radio.step=WC_BUSY;
    radio.ep=ep;
    radio.base=smem;
    radio.mailbox=mailbox;
    radio.tx=smem+ep.desc;
    radio.rx=radio.tx+ep.half;
    radio.fifo=smem+ep.data;
    radio.local=radio.sequence=radio.sectors=0;
    if (!live() || radio.tx[ep.half-1] || radio.tx[ep.half-2] ||
        radio.rx[ep.half-1] || radio.rx[ep.half-2]) return radio.step=WC_BUSY;
    radio.nv=nv;
    radio.checked=now;
    flag(radio.tx,RI,0);
    flag(radio.tx,HEAD,0);
    flag(radio.tx,TAIL,0);
    flag(radio.tx,BLOCK,1);
    state(1);
    return advance(WC_OPENING,now);
}

// All outbound WCNSS control messages on this board are word-aligned.
static int send_ctrl(unsigned type,unsigned n) {
    unsigned h=radio.ep.half,mask=radio.ep.ring-1;
    unsigned head=radio.tx[h-1],tail=radio.tx[h-2];
    unsigned len=(type==NV_REQ ? 16 : 8)+n;
    if ((head|tail)&3 || head>mask || tail>mask) return -1;
    if (((tail-head-1)&mask)<len+20) return 0;
    uint32_t hdr[9]={len,0,0,0,0,type,len,radio.sequence,n};
    if (radio.sequence*NV_FRAGMENT+n==NV_SIZE) hdr[7]|=1u<<16;
    flag(radio.tx,TAIL,0);
    for (unsigned i=0;i<(len+20)/4;i++) {
        radio.fifo[head/4]=i<9 ? hdr[i] : radio.fragment[i-9];
        head=(head+4)&mask;
    }
    barrier();
    radio.tx[h-1]=head;
    flag(radio.tx,HEAD,1);
    signal_pronto();
    return 1;
}
static unsigned rx_word(unsigned offset) {
    unsigned mask=radio.ep.ring-1;
    const volatile uint32_t *in=radio.fifo+radio.ep.ring/4;
    if (!(offset&3)) return in[(offset&mask)/4];
    unsigned value=0;
    for (unsigned i=0;i<4;i++) {
        unsigned p=(offset+i)&mask;
        value|=((in[p/4]>>(8*(p%4)))&255u)<<(8*i);
    }
    return value;
}
static int receive_ctrl(unsigned type,unsigned len,unsigned *status) {
    unsigned h=radio.ep.half,mask=radio.ep.ring-1;
    flag(radio.rx,HEAD,0);
    unsigned head=radio.rx[h-1],tail=radio.rx[h-2];
    if (head>mask || tail>mask) return -1;
    unsigned count=(head-tail)&mask;
    if (count<20) return 0;
    barrier();
    unsigned packet=rx_word(tail);
    if (packet!=len && !(h==11 && packet==12 && len==9)) return -1;
    if (count<packet+20) return 0;
    if (rx_word(tail+20)!=type || rx_word(tail+24)!=len) return -1;
    if (len>8) *status=rx_word(tail+28)&255;
    barrier();
    radio.rx[h-2]=(tail+packet+20)&mask;
    flag(radio.rx,TAIL,1);
    signal_pronto();
    return 1;
}
enum wcnss_step wcnss_poll(uint32_t now) {
    if (!running() || now-radio.checked<8) return radio.step;
    radio.checked=now;
    if (!live()) return radio.step=WC_DOWN;
    if (now-radio.since>=(radio.step==WC_ACK ? 5000u : 10000u)) return finish(WC_TIMEOUT);
    flag(radio.rx,STATE,0);
    if (radio.step==WC_OPENING) {
        if (radio.local==1) state(2);
        if (radio.rx[0]!=2) return radio.step;
        if (send_ctrl(VERSION_REQ,0)!=1) return finish(WC_PROTOCOL);
        return advance(WC_VERSION,now);
    }
    if (radio.rx[0]!=2) return finish(WC_DOWN);
    if (radio.step==WC_SENDING) {
        // Default upstream protocol, unmodified same-device persist file.
        // At most one eMMC sector per poll, with no busy wait for FIFO room.
        unsigned offset=radio.sequence*NV_FRAGMENT,n=NV_SIZE-offset;
        if (n>NV_FRAGMENT) n=NV_FRAGMENT;
        if (radio.sectors*512<n) {
            if (pixi_nv_sector(offset/512+radio.sectors,radio.fragment+128*radio.sectors))
                return finish(WC_BAD_NV);
            if (!offset && !radio.sectors && (!radio.fragment[0] || radio.fragment[0]==~0u))
                return finish(WC_BAD_NV);
            radio.sectors++;
            return radio.step;
        }
        int sent=send_ctrl(NV_REQ,n);
        if (sent<0) return finish(WC_PROTOCOL);
        if (!sent) return radio.step;
        radio.sectors=0;
        radio.sequence++;
        return advance(offset+n==NV_SIZE ? WC_ACK : WC_SENDING,now);
    }
    unsigned value=0;
    int rc=radio.step==WC_VERSION ? receive_ctrl(VERSION_RESP,12,&value) :
           radio.step==WC_ACK ? receive_ctrl(NV_RESP,9,&value) : receive_ctrl(CBC,8,&value);
    if (rc<0) return finish(WC_PROTOCOL);
    if (!rc) return radio.step;
    if (radio.step==WC_VERSION) {
        if (value!=1) return finish(WC_PROTOCOL);
        if (radio.nv!=NV_PRESENT) return finish(WC_NO_NV);
        return advance(WC_SENDING,now);
    }
    if (radio.step==WC_ACK) {
        if (value==2) return advance(WC_CBC,now);
        if (value!=1) return finish(WC_BAD_NV);
    }
    return finish(WC_CALIBRATED);
}
