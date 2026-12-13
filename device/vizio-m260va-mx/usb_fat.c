/* SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later */
/* Read only the root DIAMOND.CTW on a FAT16/FAT32 volume. */
#include "usb_update.h"
#include <string.h>

struct volume {
    const struct tv_upgrade *io;
    uint32_t fat, fat_size, root, root_sectors, data, clusters, spc, fat32;
    uint32_t chain_lba;
    uint8_t chain[512];
    uint8_t sector[512];
};

static uint32_t u16(const uint8_t *p) { return p[0] | ((uint32_t)p[1] << 8); }
static uint32_t u32(const uint8_t *p) { return u16(p) | (u16(p+2) << 16); }

static int read_block(struct volume *v, uint32_t lba) {
    void *disk = v->io->media ? v->io->media : v->io->context;
    return lba < v->io->sectors && !v->io->sector(disk, lba, v->sector);
}

static int mount(struct volume *v) {
    uint8_t *b = v->sector;
    uint32_t base = 0, extent = v->io->sectors;
    if (!read_block(v, 0) || u16(b+510) != 0xaa55) return 0;
    if (u16(b+11) != 512 || (b[0] != 0xeb && b[0] != 0xe9)) {
        for (int off = 446; off < 510; off += 16) {
            uint8_t type = b[off+4];
            if (type == 4 || type == 6 || type == 14 || type == 11 || type == 12) {
                base = u32(b+off+8);
                extent = u32(b+off+12);
                break;
            }
        }
        if (!base || base >= v->io->sectors || extent > v->io->sectors - base ||
            !read_block(v, base) || u16(b+510) != 0xaa55 || u16(b+11) != 512) return 0;
    }
    uint32_t total = u16(b+19) ? u16(b+19) : u32(b+32);
    uint32_t reserved = u16(b+14), copies = b[16];
    v->spc = b[13];
    v->fat32 = !u16(b+22);
    v->fat_size = v->fat32 ? u32(b+36) : u16(b+22);
    v->root_sectors = (u16(b+17) + 15) / 16;
    if (total > extent || !reserved || reserved >= total || !copies || copies > 2 ||
        !v->spc || v->spc > 128 || (v->spc & (v->spc-1)) || !v->fat_size ||
        v->fat_size > (total-reserved)/copies || v->fat32 != !v->root_sectors) return 0;
    uint32_t root = reserved + copies*v->fat_size;
    if (v->root_sectors >= total - root) return 0;
    v->fat = base + reserved;
    v->data = base + root + v->root_sectors;
    v->root = v->fat32 ? u32(b+44) : base + root;
    v->clusters = (total - root - v->root_sectors) / v->spc;
    if (v->clusters < 4085 || v->clusters > 0xfffffee ||
        v->fat32 != (v->clusters >= 65525)) return 0;
    return (v->clusters+1) / (v->fat32 ? 128 : 256) < v->fat_size;
}

static int valid(const struct volume *v, uint32_t cluster) {
    return cluster >= 2 && cluster - 2 < v->clusters &&
           cluster < (v->fat32 ? 0xffffff0u : 0xfff0u);
}

static int next(struct volume *v, uint32_t *cluster) {
    uint32_t per = v->fat32 ? 128 : 256;
    if (!valid(v, *cluster)) return 0;
    uint32_t lba = v->fat + *cluster / per;
    if (lba != v->chain_lba) {
        if (!read_block(v, lba)) return 0;
        memcpy(v->chain, v->sector, 512);
        v->chain_lba = lba;
    }
    unsigned slot = *cluster % per;
    uint32_t n = v->fat32 ? u32(v->chain + slot*4) & 0xfffffffu : u16(v->chain + slot*2);
    if (n >= (v->fat32 ? 0xffffff8u : 0xfff8u)) n = 0;
    else if (!valid(v, n) || n == *cluster) return 0;
    *cluster = n;
    return 1;
}

static enum update_result read_file(struct volume *v, uint32_t cluster, uint32_t length) {
    uint32_t offset = 0;
    if (!length || length > v->io->capacity) return USB_INVALID;
    for (uint32_t visited = 0; visited < v->clusters && valid(v, cluster); ++visited) {
        uint32_t lba = v->data + (cluster-2)*v->spc;
        for (unsigned i = 0; i < v->spc && offset < length; ++i) {
            if (!read_block(v, lba+i)) return USB_FAILED;
            uint32_t n = length-offset < 512 ? length-offset : 512;
            memcpy(v->io->staging+offset, v->sector, n);
            offset += n;
        }
        if (!next(v, &cluster)) return USB_INVALID;
        if (offset == length) return cluster ? USB_INVALID : USB_READY;
    }
    return USB_INVALID;
}

enum update_result tv_read_fat(const struct tv_upgrade *io, uint32_t *bytes) {
    if (!io || !io->sector || !io->staging || !io->sectors) return USB_UNAVAILABLE;
    struct volume v = {.io = io};
    if (!mount(&v)) return USB_INVALID;
    uint32_t root = v.root;
    /* Bound directory work even if a damaged FAT contains a cycle. */
    uint32_t budget = 4096;
    do {
        if (v.fat32 && !valid(&v, root)) return USB_INVALID;
        uint32_t first = v.fat32 ? v.data + (root-2)*v.spc : root;
        uint32_t count = v.fat32 ? v.spc : v.root_sectors;
        for (uint32_t i = 0; i < count; ++i) {
            if (!budget-- || !read_block(&v, first+i)) return USB_FAILED;
            for (unsigned j = 0; j < 512; j += 32) {
                const uint8_t *e = v.sector + j;
                if (!*e) return USB_NONE;
                if ((e[11] & 0x18) || memcmp(e, "DIAMOND CTW", 11)) continue;
                *bytes = u32(e+28);
                uint32_t cluster = u16(e+26);
                if (v.fat32) cluster |= u16(e+20) << 16;
                return read_file(&v, cluster, *bytes);
            }
        }
        if (!v.fat32) return USB_NONE;
        if (!next(&v, &root)) return USB_INVALID;
    } while (root);
    return USB_NONE;
}
