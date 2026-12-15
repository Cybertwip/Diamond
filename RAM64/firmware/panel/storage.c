// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
// Two provisioned sectors in the boot container's final ramdisk alignment gap.
// No partition scanning, allocation, formatting or fallback write locations.
#include "panel.h"
#if BOARD==1
#define RD_BASE 0x84000000u
#define BOOT_SECTOR (0x01f40000u/512u)
#define PREFIX 512u
#define LIMIT 0xb0000u
#define COMMAND "rdinit=/init ram64"
#else
#define RD_BASE 0x81000000u
#define BOOT_SECTOR 400480u
#define PREFIX 0u
#define LIMIT 0x10000u
#define COMMAND "ram64"
#endif

#ifdef STORAGE_TEST
extern int sector(unsigned lba, void *data, int write);
extern uint8_t tag[16];
#elif BOARD==1
#include "mt6592_msdc.h"
static int sector(unsigned lba, void *data, int write) {
    host->service(host->worker);
    return mt6592_emmc_lk_sector(lba,data,write);
}
#else
// Use only the live aboot eMMC controller. Never change rails, clocks, bus
// width, addressing mode or selected hardware partition.
#define SD(n) (*(volatile uint32_t *)(0x07824900u+(n)))
static int wait_int(unsigned bit) {
    for (unsigned i=0;i<500000;i++) {
        unsigned s=SD(0x30);
        if (s&0xffff8000u) return -1;
        if (s&bit) { SD(0x30)=bit; return 0; }
    }
    return -1;
}
static int sector(unsigned lba, void *data, int write) {
    if ((SD(0x2c)&7)!=7 || (SD(0x24)&3) || !(SD(0x28)&256)) return -1;
    uint32_t *p=data;
    SD(0x30)=~0u;
    SD(4)=0x10200;
    SD(8)=lba;
    SD(12)=((write ? 24u : 17u)<<24) | (0x3au<<16) | (write ? 0 : 16);
    if (wait_int(1) || (SD(0x10)&0xfdffe008u) || wait_int(write ? 16 : 32)) return -1;
    for (unsigned i=0;i<128;i++) {
        if (write) SD(0x20)=p[i];
        else p[i]=SD(0x20);
    }
    return wait_int(2);
}
int pixi_nv_read(unsigned lba,uint32_t data[128]) {
    // Only primary GPT sectors and the 9006W persist partition.
    if (!(lba>=1 && lba<=33) && lba-4849664u>=65536) return -1;
    return sector(lba,data,0);
}
#endif
#ifndef STORAGE_TEST
#define tag ((const uint8_t *)(RD_BASE+256))
#endif
struct settings prefs;
struct record {
    uint8_t magic[8], id[16];
    uint32_t board, version, sequence;
    struct settings data;
    uint8_t reserved[508-36-sizeof(struct settings)];
    uint32_t crc;
};
_Static_assert(sizeof(struct record)==512,"one sector");
static int recognized(const struct record *r) {
    return !memcmp(r->magic,"RAM64CFG",8) && !memcmp(r->id,tag,16) &&
           r->board==BOARD && r->version==1;
}
static int valid(const struct record *r) {
    return recognized(r) && r->crc==crc32_bytes(r,508) && r->data.language<9 &&
           !r->data.wifi.ssid[32] && r->data.wifi.secure<=1 && r->data.transport<=LINK_WIFI;
}
static int locate(struct record pair[2], unsigned *first) {
    uint32_t header[128];
    if (sector(BOOT_SECTOR,header,0) || memcmp(header,"ANDROID!",8) ||
        header[3]!=0x80008000u || header[5]!=RD_BASE || header[6] || header[9]!=2048 ||
        memcmp(header+16,COMMAND,sizeof(COMMAND))) return -1;
    unsigned kernel=header[2], rd=header[4];
#if BOARD==2
    if (kernel<32768 || kernel>0x14000 || kernel%4 || rd!=1024) return -1;
#else
    if (kernel<=PREFIX || kernel>=32768+PREFIX) return -1;
#endif
    if (rd<=PREFIX+512 || rd>LIMIT ||
        rd%2048!=1024) return -1;
    unsigned start=BOOT_SECTOR+4+4*((kernel+2047)/2048);
    if (sector(start+PREFIX/512,header,0) || memcmp(header+64,tag,16)) return -1;
    *first=start+rd/512;
    for (unsigned i=0;i<2;i++)
        if (sector(*first+i,&pair[i],0)) return -1;
    if (!valid(pair)) return valid(pair+1) ? 1 : -1;
    return valid(pair+1) && (int32_t)(pair[1].sequence-pair[0].sequence)>0;
}
int settings_load(void) {
    struct record pair[2];
    unsigned first;
    int slot=locate(pair,&first);
    if (slot<0) return -1;
    prefs=pair[slot].data;
    return 0;
}
static int write_checked(unsigned lba, struct record *record) {
    struct record check;
    return !valid(record) || sector(lba,record,1) || sector(lba,&check,0) ||
           memcmp(&check,record,512) ? -1 : 0;
}
int settings_save(void) {
    struct record pair[2], next;
    unsigned first;
    int slot=locate(pair,&first);
    if (slot<0 || !recognized(&pair[1-slot])) return -1;
    int changed=memcmp(&pair[slot].data,&prefs,sizeof prefs);
    int scrub=memcmp(&pair[slot].data.wifi,&prefs.wifi,sizeof prefs.wifi);
    if (!changed && !memcmp(&pair[1-slot].data.wifi,&prefs.wifi,sizeof prefs.wifi)) return 0;
    next=pair[slot];
    next.sequence++;
    next.data=prefs;
    next.crc=crc32_bytes(&next,508);
    if (write_checked(first+1-slot,&next)) return -1;
    // Once verified, also replace the old profile so a damaged new record
    // cannot silently rejoin a forgotten network on the next boot.
    if (!scrub) return 0;
    next.sequence++;
    next.crc=crc32_bytes(&next,508);
    return write_checked(first+slot,&next);
}
