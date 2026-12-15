// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
// Execute the linked panel in QEMU, including the actual compiler-generated
// settings copies. Native tests alone allow unaligned accesses that can
// abort the physical worker before it reaches the menu.
#include "panel.h"
#include "panel_config.h"

asm(".arm\n"
    ".text\n"
    ".global _start\n"
    "_start:\n"
    "cpsid if\n"
    "ldr sp, =0x80018000\n"
    "ldr r0, =vectors\n"
    "mcr p15,0,r0,c12,c0,0\n"
    "mrc p15,0,r0,c1,c0,2\n"    // same VFP state as firmware/start.S
    "orr r0,r0,#(15<<20)\n"
    "mcr p15,0,r0,c1,c0,2\n"
    "isb\n"
    "mov r0,#(1<<30)\n"
    "vmsr fpexc,r0\n"
    "mrc p15,0,r0,c1,c0,0\n"
    "orr r0,r0,#2\n"              // SCTLR.A, MMU remains off
    "mcr p15,0,r0,c1,c0,0\n"
    "isb\n"
    "b run\n"
    ".balign 32\n"
    "vectors:\n"
    ".rept 8\n b fault\n .endr\n"
    "fault:\n"
    "ldr sp, =0x80060000\n"
    "mov r0,#255\n"
    "b finish\n");

__attribute__((noreturn)) void finish(unsigned status) {
    unsigned args[]={0x20026,status};
    register unsigned operation asm("r0")=0x20; // SYS_EXIT_EXTENDED
    register unsigned *parameters asm("r1")=args;
    asm volatile("svc #0x123456" : "+r"(operation) : "r"(parameters) : "memory");
    for (;;) {}
}
#define CHECK(c) do { if (!(c)) finish(__LINE__); } while (0)
#define DISK ((uint32_t *)0x40600000u)
#define PANEL ((panel_fn)PANEL_ENTRY)
#define SETTINGS (*(struct settings *)ADDR_prefs)
static unsigned clock_ms,key,reads,writes;
static struct controls io={.fb=(void *)0x82700000u};

// Only the in-memory copy of boot.img is writable. The two real settings
// sectors at the end of its alignment gap supply the initial profile.
static int sector(unsigned lba,void *data,int write) {
    unsigned index=lba-(BOARD==1 ? 0x1f40000u/512u : 400480u);
    CHECK(index<IMAGE_SIZE/512);
    uint32_t *disk=DISK+index*128,*p=data;
    for (int i=0;i<128;i++) {
        if (write) disk[i]=p[i];
        else p[i]=disk[i];
    }
    if (write) ++writes; else ++reads;
    return 0;
}
static void pins(void) {}
static unsigned sample(void) { return key; }
static unsigned ticks(void) { return clock_ms+=15; }
static void substitute(uintptr_t address,void *stub) {
    // QEMU virt has no board keypad, timer or eMMC. Redirect their entry
    // points in guest RAM after verifying the original panel CRC.
    volatile uint32_t *entry=(void *)address;
    entry[0]=0xe51ff004; // ldr pc, [pc, #-4]
    entry[1]=(uintptr_t)stub;
}
static unsigned button(unsigned input) {
    unsigned flags=0;
    for (int i=0;i<12;i++) {
        key=i<6 ? NONE : input;
        flags=PANEL(&io,0);
    }
    return flags;
}
// Include odd offsets in SSIDs and packet buffers, even if the toolchain
// happens to word-align the settings object in this particular build.
#define FN(name) ((__typeof__(&name))ADDR_##name)
static void check_bytes(void) {
    _Alignas(4) unsigned char a[sizeof(struct settings)+8],b[sizeof a];
    for (unsigned i=0;i<sizeof a;i++) a[i]=i;
    for (unsigned i=0;i<4;i++) for (unsigned j=0;j<4;j++) {
        unsigned char *dst=b+4+i,*src=a+j;
        for (unsigned n=0;n<=sizeof(struct settings);n++) {
            FN(memset)(b,255,sizeof b);
            CHECK(FN(memcpy)(dst,src,n)==dst && !FN(memcmp)(src,dst,n));
            for (unsigned k=0;k<n;k++) CHECK(dst[k]==src[k]);
            CHECK(FN(memset)(dst,0x175,n)==dst);
            for (unsigned k=0;k<n;k++) CHECK(dst[k]==0x75);
            CHECK(dst[-1]==255 && dst[n]==255);
        }
    }
#if BOARD==1
    const char *s="xRAM64: worker\r\n"+1;
    CHECK(FN(strlen)(s)==15 && !FN(strcmp)(s,"RAM64: worker\r\n"));
    CHECK(FN(strchr)(s,':')==s+5 && !FN(strchr)(s,'z'));
    CHECK(FN(strstr)(s,"worker")==s+7 && !FN(strstr)(s,"missing"));
    CHECK(!FN(strncmp)(s,"RAM64",5) && FN(strncmp)(s,"RAM64",6)>0);
#endif
}
void run(void) {
    unsigned offset=BOARD==1 ? 2048+((DISK[2]+2047)&~2047u)+512 :
                             2048+DISK[2]-((PANEL_SIZE+3)&~3u)-512;
    CHECK(offset+512+PANEL_SIZE<=IMAGE_SIZE);
    volatile uint8_t *target=(void *)(PANEL_ENTRY-512);
    for (unsigned i=0;i<PANEL_SIZE+512;i++) target[i]=((uint8_t *)DISK)[offset+i];
    CHECK(crc32_bytes((void *)PANEL_ENTRY,PANEL_SIZE)==PANEL_CRC);
    substitute(ADDR_sector,sector);
    substitute(ADDR_hw_init,pins);
    substitute(ADDR_ticks_ms,ticks);
    substitute(ADDR_sample_key,sample);
    asm volatile("dsb sy\n isb" ::: "memory");
    PANEL(&io,1);
    CHECK(reads==4 && !writes);
    for (unsigned i=0;i<300;i++) CHECK(PANEL(&io,0)==0);
    io.configured=1;
    CHECK(!(button(NONE)&PREFER_WIFI));
    CHECK(button(POWER)&SHOWING);
    unsigned choose=BOARD==1 ? ACCEPT : POWER;
    button(DOWN); button(DOWN); button(choose); button(DOWN); button(choose);
    CHECK(SETTINGS.language==1 && writes==1);
    button(DOWN); button(choose); button(DOWN); button(choose);
    CHECK(SETTINGS.transport==LINK_USB && writes==2);
    PANEL(&io,1);
    CHECK(SETTINGS.language==1 && SETTINGS.transport==LINK_USB);
    check_bytes();
    finish(0);
}
