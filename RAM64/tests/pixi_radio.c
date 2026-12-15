// Offline 9006W shared-memory and persist fixtures, no on-device I/O.
#include <assert.h>
#include "wcnss.c"
#include "pixi_nv.c"
static uint32_t ram[SMEM_SIZE/4],gpt[34][128],volume[256][128];
static unsigned reads;
int pixi_nv_read(unsigned lba,uint32_t data[128]) {
    ++reads;
    if (lba>=1 && lba<=33) memcpy(data,gpt[lba],512);
    else if (lba-PERSIST_START<256) memcpy(data,volume[lba-PERSIST_START],512);
    else { assert(0); return -1; }
    return 0;
}
static void allocate(unsigned id,unsigned addr,unsigned bytes) {
    unsigned *p=ram+TOC/4+id*4;
    p[0]=1; p[1]=addr; p[2]=bytes;
}
static void smd(void) {
    assert(!wcnss_probe(ram).smem);
    ram[23]=11u<<16;
    ram[48]=1; ram[49]=0x20000; ram[50]=SMEM_SIZE-ram[49];
    assert(wcnss_probe(ram).smem);
    for (unsigned t=0;t<2;t++) {
        unsigned table=t?266:13,info=t?138:14,fifo=t?202:338, half=t?11:5;
        uint32_t *entry=ram+0x4000/4;
        allocate(table,0x4000,2048);
        memcpy(entry,t?"WLAN_CTRL":"WCNSS_CTRL",t?10:11);
        entry[5]=2; entry[6]=0x206; entry[7]=1;
        allocate(info+2,0x6000,half*8);
        allocate(fifo+2,0x8000,0x4000);
        uint32_t *remote=ram+0x6000/4+half;
        remote[0]=2;
        struct wcnss_status s=wcnss_probe(ram);
        assert((t?s.wlan:s.ctrl)==WCNSS_OPEN);
        entry[6]=0x203;
        s=wcnss_probe(ram);
        assert((t?s.wlan:s.ctrl)==WCNSS_ABSENT);
        entry[6]=0x206;
        remote[half-1]=0x2000;
        s=wcnss_probe(ram);
        assert((t?s.wlan:s.ctrl)==WCNSS_INVALID);
        remote[half-1]=0;
        allocate(fifo+2,0x1f000,0x4000);
        s=wcnss_probe(ram);
        assert((t?s.wlan:s.ctrl)==WCNSS_INVALID);
        allocate(table,0,0);
        memset(entry,0,32);
    }
}
static void inode(unsigned n,unsigned type,unsigned size,unsigned addr) {
    uint32_t *p=volume[16+(n-1)/2]+((n-1)%2)*64;
    p[0]=type; p[1]=size; p[8]=0x80000;
    p[10]=0x1f30a; p[11]=4;
    p[14]=(size+4095)/4096;
    p[15]=addr;
}
static void persist(void) {
    assert(pixi_nv_probe()==NV_LAYOUT && reads==1);
    unsigned *p=gpt[1];
    memcpy(p,"EFI PART",8);
    p[3]=92; p[6]=1; p[18]=2; p[20]=128; p[21]=128;
    unsigned *e=gpt[8]+32;
    e[0]=0x6c95e238; e[1]=0x4ba8e343; e[2]=0x818689b4; e[3]=0x0bad22ed;
    e[8]=PERSIST_START; e[10]=PERSIST_START+SECTORS-1;
    for (unsigned i=0;i<7;i++) ((uint8_t *)(e+14))[2*i]="persist"[i];
    p[22]=crc32_bytes(gpt+2,32*512);
    p[4]=crc32_bytes(p,92);
    unsigned *s=volume[2];
    s[0]=64; s[1]=8192; s[6]=2; s[8]=8192; s[10]=64;
    s[14]=0xef53; s[22]=256; s[24]=0x42;
    volume[8][2]=2;
    inode(2,0x4000,4096,10);
    inode(13,0x8000,NV_SIZE,12);
    unsigned *d=volume[80];
    const char *name="WCNSS_qcom_wlan_nv.bin";
    d[0]=13; d[1]=4096 | (strlen(name)<<16);
    memcpy(d+2,name,strlen(name));
    assert(pixi_nv_probe()==NV_PRESENT);
    inode(13,0xa000,NV_SIZE,12);
    assert(pixi_nv_probe()==NV_ABSENT);
    inode(13,0x8000,NV_SIZE,8190);
    assert(pixi_nv_probe()==NV_ABSENT);
    inode(13,0x8000,8,12);
    assert(pixi_nv_probe()==NV_ABSENT);
    gpt[5][0]^=1;
    reads=0;
    assert(pixi_nv_probe()==NV_LAYOUT && reads==33);
}
int main(void) { smd(); persist(); }
