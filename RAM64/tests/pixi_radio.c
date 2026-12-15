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
enum { RING=4096 };
static uint32_t *tx=ram+0x6000/4,*rx,*fifo=ram+0x8000/4,doorbell;
static unsigned half,ms;
static void endpoint(unsigned width) {
    memset(ram,0,sizeof ram);
    memset(&radio,0,sizeof radio);
    ms=~0u-80;
    doorbell=0;
    half=width;
    rx=tx+half;
    ram[23]=11u<<16;
    ram[48]=1; ram[49]=0x20000; ram[50]=SMEM_SIZE-ram[49];
    allocate(13,0x4000,2048);
    uint32_t *entry=ram+0x4000/4;
    memcpy(entry,"WCNSS_CTRL",11);
    entry[5]=2; entry[6]=0x206; entry[7]=1;
    allocate(14+2,0x6000,half*8);
    allocate(338+2,0x8000,2*RING);
    rx[0]=1;
}
static void respond(unsigned type,unsigned len,unsigned data) {
    unsigned size=len==9 && half==11 ? 12 : len;
    uint32_t response[8]={size,0,0,0,0,type,len,data};
    uint8_t *dst=(uint8_t *)fifo+RING;
    unsigned head=rx[half-1];
    for (unsigned i=0;i<20+size;i++)
        dst[(head+i)%RING]=((uint8_t *)response)[i];
    rx[half-1]=(head+20+size)%RING;
}
static enum wcnss_step poll_once(void) { return wcnss_poll(ms+=8); }
static void open_ctrl(void) {
    assert(wcnss_begin(ram,&doorbell,NV_PRESENT,ms)==WC_OPENING);
    assert(doorbell==1u<<17 && tx[0]==1);
    assert(poll_once()==WC_OPENING && tx[0]==2 && tx[half-1]==0);
    rx[0]=2;
    assert(poll_once()==WC_VERSION);
    assert(tx[half-1]==28 && fifo[0]==8 && fifo[5]==VERSION_REQ && fifo[6]==8);
    tx[half-2]=28;
}
static unsigned pull(unsigned index) {
    return fifo[((tx[half-2]/4)+index)%(RING/4)];
}
static void transfer(unsigned width,unsigned status) {
    endpoint(width);
    open_ctrl();
    respond(VERSION_RESP,12,0x00000501);
    assert(poll_once()==WC_SENDING);
    unsigned n=0;
    for (unsigned seq=0;n<NV_SIZE;seq++) {
        unsigned count=NV_SIZE-n;
        if (count>NV_FRAGMENT) count=NV_FRAGMENT;
        unsigned old=reads;
        for (unsigned i=radio.sectors*512;i<count;i+=512) {
            assert(poll_once()==WC_SENDING);
            old++;
            assert(reads==old);
        }
        int end=n+count==NV_SIZE;
        assert(poll_once()==(end ? WC_ACK : WC_SENDING));
        assert(((tx[half-1]-tx[half-2])&(RING-1))==36+count);
        assert(pull(0)==16+count && pull(5)==NV_REQ && pull(6)==16+count);
        assert(pull(7)==(seq|(end<<16)) && pull(8)==count);
        for (unsigned i=0;i<count;i+=4) assert(pull(9+i/4)==1+(n+i)/4);
        n+=count;
        if (seq==0) {
            // A full FIFO must stall this transfer without rewriting packet 0.
            for (unsigned i=0;i<10;i++) assert(poll_once()==WC_SENDING);
            assert(tx[half-1]==28+36+count && pull(7)==0);
            // The second fragment is already staged and waiting for space.
            assert(radio.sectors==NV_FRAGMENT/512);
        }
        tx[half-2]=tx[half-1];
    }
    respond(NV_RESP,9,status);
    if (status==2) {
        assert(poll_once()==WC_CBC && tx[0]==2);
        respond(CBC,8,0);
    }
    assert(poll_once()==(status ? WC_CALIBRATED : WC_BAD_NV));
    assert(!tx[0] && rx[half-1]==rx[half-2]);
}
static void handoff(void) {
    endpoint(5);
    tx[0]=2;
    assert(wcnss_begin(ram,&doorbell,NV_PRESENT,0)==WC_BUSY && !doorbell);
    tx[0]=0;
    allocate(50,0x8000,16);
    assert(wcnss_begin(ram,&doorbell,NV_PRESENT,0)==WC_BUSY && !doorbell);
    endpoint(11);
    open_ctrl();
    respond(VERSION_RESP,12,2); // unfamiliar version
    assert(poll_once()==WC_PROTOCOL && !tx[0]);
    endpoint(5);
    open_ctrl();
    assert(wcnss_poll(ms+10000)==WC_TIMEOUT && !tx[0]);
    endpoint(5);
    open_ctrl();
    doorbell=0;
    allocate(338+2,0x9000,2*RING); // relocated underlying channel
    assert(poll_once()==WC_DOWN && !doorbell);
    for (unsigned i=0;i<NV_SIZE/4;i++) volume[96+i/128][i%128]=i+1;
    transfer(5,1);
    transfer(5,2);
    transfer(11,2);
    transfer(11,0);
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
    uint32_t scratch[128];
    assert(pixi_nv_sector(59,scratch)<0);
    memset(volume[96+58],0xa5,512);
    assert(!pixi_nv_sector(58,scratch));
    assert(scratch[29]==0xa5a5a5a5 && scratch[30]==0 && scratch[127]==0);
    handoff();
    inode(13,0xa000,NV_SIZE,12);
    assert(pixi_nv_probe()==NV_ABSENT);
    assert(pixi_nv_sector(0,scratch)<0);
    inode(13,0x8000,NV_SIZE,8190);
    assert(pixi_nv_probe()==NV_ABSENT);
    inode(13,0x8000,8,12);
    assert(pixi_nv_probe()==NV_ABSENT);
    gpt[5][0]^=1;
    reads=0;
    assert(pixi_nv_probe()==NV_LAYOUT && reads==33);
}
int main(void) { smd(); persist(); }
