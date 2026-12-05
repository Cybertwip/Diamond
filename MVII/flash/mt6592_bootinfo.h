#ifndef MT6592_BOOTINFO_H
#define MT6592_BOOTINFO_H

#include <stdint.h>

enum {
    MT6592_BOOT_HANDOFF_MAGIC = 0x4d37484fu, /* M7HO */
    MT6592_BOOT_HANDOFF_VERSION = 2u,
    MT6592_BOOT_HANDOFF_FLAG_FRAMEBUFFER = 1u << 0,
    MT6592_BOOT_HANDOFF_FLAG_BOOT_VOLUME = 1u << 1,
};

typedef struct {
    uint32_t magic;
    uint32_t version;
    uint32_t entry_r0;
    uint32_t entry_r1;
    uint32_t entry_r2;
    uint32_t entry_r3;
    uint32_t flags;
    uint32_t fb_addr;
    uint32_t fb_width;
    uint32_t fb_height;
    uint32_t fb_pitch;
    uint32_t fb_bpp;
    uint32_t boot_volume_serial;
    char boot_volume_label[12];
} mt6592_boot_handoff_t;

const mt6592_boot_handoff_t* mt6592_bootinfo_init(uint32_t r0, uint32_t r1, uint32_t r2, uint32_t r3);
int mt6592_bootinfo_is_valid(const mt6592_boot_handoff_t* handoff);
void mt6592_bootinfo_set_framebuffer(uint32_t addr, uint32_t width, uint32_t height, uint32_t pitch, uint32_t bpp);
int mt6592_bootinfo_probe_bootargs_for_framebuffer(uint32_t bootarg_addr, uint32_t bootarg_size);
int mt6592_bootinfo_framebuffer(const mt6592_boot_handoff_t* handoff, uint32_t* addr, uint32_t* width,
                                uint32_t* height, uint32_t* pitch, uint32_t* bpp);
void mt6592_bootinfo_set_boot_volume(uint32_t serial, const char label[12]);
int mt6592_bootinfo_boot_volume(const mt6592_boot_handoff_t* handoff, uint32_t* serial, char label[12]);
void mt6592_bootinfo_uart_dump(const mt6592_boot_handoff_t* handoff);

#endif
