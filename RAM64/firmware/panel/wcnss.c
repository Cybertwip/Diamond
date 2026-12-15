// SPDX-License-Identifier: GPL-2.0-only
// MSM8916 Pronto handoff, based on Qualcomm's SMEM and SMD layouts in
// drivers/soc/qcom/smem.c and drivers/rpmsg/qcom_smd.c. Read-only until
// the board has a verified PAS boot and WCN3620 power sequence.
#include "wcnss.h"

enum { SMEM_SIZE=0x100000, TOC=208, ITEMS=512, TABLE_END=TOC+16*ITEMS };
struct smem_region { const volatile uint32_t *words; unsigned bound; };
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
static enum wcnss_channel channel(struct smem_region region,unsigned info,unsigned fifo) {
    unsigned size=0,bytes=0;
    const volatile uint32_t *p=item(region,info,&size);
    if (!p || (size!=40 && size!=88) || !item(region,fifo,&bytes) ||
        bytes<64 || (bytes&(bytes-1))) return WCNSS_INVALID;
    unsigned half=size/8;
    for (unsigned i=half;i<=half*2;i+=half)
        if (p[i-2]>=bytes/2 || p[i-1]>=bytes/2) return WCNSS_INVALID;
    unsigned remote=p[half];
    if (remote>6) return WCNSS_INVALID;
    return remote==1 || remote==2 ? WCNSS_OPEN : WCNSS_CLOSED;
}
struct wcnss_status wcnss_probe(const volatile uint32_t *smem) {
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
                channel(region,base[t][1]+id,base[t][2]+id);
        }
    }
    return result;
}
