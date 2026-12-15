// SPDX-License-Identifier: GPL-2.0-only
// Read only the two OEM persist paths used by Diamond's 9006W runtime.
// No mount, journal replay, external links, formatting or substitute NV.
#include "panel.h"
#include "wcnss.h"
enum { PERSIST_START=4849664, SECTORS=65536, BLOCKS=(NV_SIZE+4095)/4096 };
static uint32_t sector_data[128];
static unsigned nv_blocks[BLOCKS];
static int mapped;
static unsigned short le16(const uint8_t *b) { return b[0] | (b[1]<<8); }
static unsigned le32(const uint8_t *b) { return le16(b) | ((unsigned)le16(b+2)<<16); }
static int verify_partition(void) {
    uint32_t *p=sector_data;
    if (pixi_nv_read(1,p)) return NV_IO;
    if (memcmp(p,"EFI PART",8) || p[3]!=92 || p[6]!=1 || p[7] || p[18]!=2 ||
        p[19] || p[20]<26 || p[20]>128 || p[21]!=128) return NV_LAYOUT;
    unsigned expected=p[4], count=p[20], toc=p[22];
    p[4]=0;
    if (crc32_bytes(p,92)!=expected) return NV_LAYOUT;
    unsigned crc=~0u;
    for (unsigned i=0;i<count;i+=4) {
        if (pixi_nv_read(2+i/4,p)) return NV_IO;
        crc=crc32_update(crc,p,count-i<4 ? (count-i)*128 : 512);
        if (i==24) {
            // Entry 26, including the unique 9006W persist type and range.
            static const unsigned type[]={0x6c95e238,0x4ba8e343,0x818689b4,0x0bad22ed};
            const uint32_t *e=p+32;
            if (memcmp(e,type,16) || e[8]!=PERSIST_START || e[9] || e[10]!=PERSIST_START+SECTORS-1 ||
                e[11] || memcmp(e+14,"p\0e\0r\0s\0i\0s\0t\0\0",16)) return NV_LAYOUT;
        }
    }
    return ~crc==toc ? NV_PRESENT : NV_LAYOUT;
}
static const uint8_t *read_sector(unsigned index) {
    if (index>=SECTORS || pixi_nv_read(PERSIST_START+index,sector_data)) return NULL;
    return (const uint8_t *)sector_data;
}
// Small 9006W persist volume, 4 KiB blocks, single block group,
// inline extents. Ignore unsupported filesystems and symlinks.
struct fs { unsigned blocks,inodes,table,per_sector; };
struct inode { unsigned size; uint8_t ext[60]; };
static int load(const struct fs *fs,unsigned ino,unsigned type,struct inode *out) {
    if (!ino || ino>fs->inodes) return -1;
    --ino;
    const uint8_t *p=read_sector(fs->table*8+ino/fs->per_sector);
    if (!p) return -1;
    p+=(ino%fs->per_sector)*(512/fs->per_sector);
    if ((le16(p)&0xf000)!=type || !(le32(p+32)&0x80000) || le32(p+108) ||
        le16(p+40)!=0xf30a || le16(p+46) || le16(p+42)>4) return -1;
    out->size=le32(p+4);
    memcpy(out->ext,p+40,60);
    return 0;
}
static unsigned physical(const struct fs *fs,const struct inode *in,unsigned file_block) {
    for (unsigned i=0;i<le16(in->ext+2);i++) {
        const uint8_t *e=in->ext+12*(i+1);
        unsigned delta=file_block-le32(e),n=le16(e+4),base=le32(e+8);
        if (delta<n && n<=32768 && !le16(e+6) && base && base<fs->blocks && n<=fs->blocks-base)
            return base+delta;
    }
    return 0;
}
static unsigned child(const struct fs *fs,unsigned parent,const char *name) {
    struct inode dir;
    if (load(fs,parent,0x4000,&dir) || dir.size>4*4096 || (dir.size%4096)) return 0;
    static uint32_t block[1024];
    for (unsigned i=0;i<dir.size/4096;i++) {
        unsigned b=physical(fs,&dir,i);
        if (!b) return 0;
        for (unsigned j=0;j<8;j++)
            if (pixi_nv_read(PERSIST_START+b*8+j,block+128*j)) return 0;
        for (unsigned off=0;off+8<=4096;) {
            const uint8_t *e=(const uint8_t *)block+off;
            unsigned n=le16(e+4);
            if ((n&3) || n<8u+e[6] || n>4096-off) return 0;
            if (le32(e) && e[6]==strlen(name) && !memcmp(e+8,name,e[6])) return le32(e);
            off+=n;
        }
    }
    return 0;
}
enum nv_status pixi_nv_probe(void) {
    mapped=0;
    int rc=verify_partition();
    if (rc!=NV_PRESENT) return rc;
    const uint8_t *s=read_sector(2);
    if (!s) return NV_IO;
    if (le16(s+56)!=0xef53 || le32(s+24)!=2 || le32(s+20) ||
        (le32(s+96)&~0x2c2u) || (le16(s+88)!=128 && le16(s+88)!=256)) return NV_LAYOUT;
    struct fs fs={le32(s+4),le32(s),0,512u/le16(s+88)};
    if (!fs.blocks || fs.blocks>SECTORS/8 || fs.blocks>le32(s+32) ||
        !fs.inodes || fs.inodes>le32(s+40) || fs.inodes>fs.blocks*8*fs.per_sector) return NV_LAYOUT;
    const uint8_t *group=read_sector(8);
    if (!group) return NV_IO;
    fs.table=le32(group+8);
    if (!fs.table || fs.table>=fs.blocks || fs.inodes>(fs.blocks-fs.table)*8*fs.per_sector) return NV_LAYOUT;
    const char *name="WCNSS_qcom_wlan_nv.bin";
    unsigned ino=child(&fs,2,name);
    if (!ino) ino=child(&fs,child(&fs,child(&fs,2,"wlan"),"prima"),name);
    struct inode file;
    if (load(&fs,ino,0x8000,&file) || file.size!=NV_SIZE) return NV_ABSENT;
    for (unsigned i=0;i<BLOCKS;i++) {
        unsigned b=physical(&fs,&file,i);
        if (!b) return NV_ABSENT;
        // A normal ext4 file has no aliases or blocks in the inode table.
        unsigned table_end=fs.table+(fs.inodes+8*fs.per_sector-1)/(8*fs.per_sector);
        if (b<2 || (b>=fs.table && b<table_end)) return NV_LAYOUT;
        for (unsigned j=0;j<i;j++) if (b==nv_blocks[j]) return NV_LAYOUT;
        nv_blocks[i]=b;
    }
    mapped=1;
    return NV_PRESENT;
}
int pixi_nv_sector(unsigned index,uint32_t data[128]) {
    if (!mapped || index>=(NV_SIZE+511)/512) return -1;
    if (pixi_nv_read(PERSIST_START+nv_blocks[index/8]*8+index%8,data)) {
        mapped=0;
        return -1;
    }
    // Don't pass the last sector's filesystem slack to the radio.
    if (index==NV_SIZE/512) memset((uint8_t *)data+NV_SIZE%512,0,512-NV_SIZE%512);
    return 0;
}
