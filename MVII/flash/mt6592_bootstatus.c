#include "mt6592_bootstatus.h"
#include "mt6592_msdc.h"

static mt6592_boot_status_t g_status;
static uint8_t g_status_sector[MT6592_BOOT_STATUS_SIZE];

// Static compilation assertion checking structure bounds
typedef char mt6592_boot_status_size_check[(sizeof(mt6592_boot_status_t) <= MT6592_BOOT_STATUS_SIZE) ? 1 : -1];

static void zero_bytes(void* ptr, uint32_t len) {
    uint8_t* p = (uint8_t*)ptr;
    while (len--) *p++ = 0;
}

static void copy_bytes(uint8_t* dst, const uint8_t* src, uint32_t len) {
    while (len--) *dst++ = *src++;
}

static int readable_handoff_pointer(uint32_t addr, uint32_t size) {
    if ((addr & 3u) != 0u || size < 4u) return 0;
    if (addr >= 0x10000000u && addr < 0x12000000u && size <= 0x02000000u - (addr - 0x10000000u)) return 1;
    if (addr >= 0x80000000u && addr < 0xc0000000u && size <= 0x40000000u - (addr - 0x80000000u)) return 1;
    return 0;
}

void mt6592_bootstatus_init(void) {
    zero_bytes(&g_status, sizeof(g_status));
    g_status.magic = MT6592_BOOT_STATUS_MAGIC;         // This assigns 0x5342374d ("MB7S")
    g_status.version = MT6592_BOOT_STATUS_VERSION;
    g_status.record_size = sizeof(g_status);
}

void mt6592_bootstatus_set_handoff(const mt6592_boot_handoff_t* handoff) {
    uint32_t fb_addr = 0;
    uint32_t fb_width = 0;
    uint32_t fb_height = 0;
    uint32_t fb_pitch = 0;
    uint32_t fb_bpp = 0;
    
    if (!mt6592_bootinfo_is_valid(handoff)) return;
    
    g_status.entry_r0 = handoff->entry_r0;
    g_status.entry_r1 = handoff->entry_r1;
    g_status.entry_r2 = handoff->entry_r2;
    g_status.entry_r3 = handoff->entry_r3;
    g_status.bootarg_addr = handoff->entry_r1;
    g_status.bootarg_size = handoff->entry_r2;
    
    if (readable_handoff_pointer(handoff->entry_r1, handoff->entry_r2)) {
        volatile const uint32_t* words = (volatile const uint32_t*)(uintptr_t)handoff->entry_r1;
        uint32_t count = handoff->entry_r2 / 4u;
        if (count > 6u) count = 6u;
        for (uint32_t i = 0; i < count; ++i) g_status.bootarg_words[i] = words[i];
    }
    
    if (mt6592_bootinfo_framebuffer(handoff, &fb_addr, &fb_width, &fb_height, &fb_pitch, &fb_bpp)) {
        mt6592_bootstatus_set_framebuffer(fb_addr, fb_width, fb_height, fb_pitch, fb_bpp, 0u);
    }
}

void mt6592_bootstatus_set_image_base(uint32_t image_base) {
    g_status.image_base = image_base;
}

void mt6592_bootstatus_set_framebuffer(uint32_t addr, uint32_t width, uint32_t height, uint32_t pitch, uint32_t bpp,
                                       uint32_t bound) {
    g_status.fb_addr = addr;
    g_status.fb_width = width;
    g_status.fb_height = height;
    g_status.fb_pitch = pitch;
    g_status.fb_bpp = bpp;
    if (bound) {
        g_status.flags |= MT6592_BOOT_STATUS_FLAG_FRAMEBUFFER_BOUND;
    } else {
        g_status.flags &= ~MT6592_BOOT_STATUS_FLAG_FRAMEBUFFER_BOUND;
    }
}

void mt6592_bootstatus_set_storage(uint32_t count, uint32_t boot_volume_present, uint32_t boot_volume_serial) {
    g_status.storage_count = count;
    g_status.boot_volume_present = boot_volume_present;
    g_status.boot_volume_serial = boot_volume_serial;
    if (count != 0u) g_status.flags |= MT6592_BOOT_STATUS_FLAG_STORAGE_READY;
    if (boot_volume_present != 0u) {
        g_status.flags |= MT6592_BOOT_STATUS_FLAG_BOOT_VOLUME;
    } else {
        g_status.flags &= ~MT6592_BOOT_STATUS_FLAG_BOOT_VOLUME;
    }
}

void mt6592_bootstatus_set_visible(uint32_t mmsys_cg_con0, uint32_t mmsys_cg_con1, uint32_t lcm_rst_b,
                                   uint32_t disp_pwm_probe_base) {
    g_status.mmsys_cg_con0 = mmsys_cg_con0;
    g_status.mmsys_cg_con1 = mmsys_cg_con1;
    g_status.mmsys_lcm_rst_b = lcm_rst_b;
    g_status.disp_pwm_probe_base = disp_pwm_probe_base;
}

void mt6592_bootstatus_set_visible_extra(uint32_t pwm_gpio_mode, uint32_t bls_en, uint32_t bls_con0,
                                         uint32_t bls_con1, uint32_t bls_debug, uint32_t disp_pwm_con0,
                                         uint32_t disp_pwm_con1, uint32_t pwm_gpio_data) {
    g_status.pwm_gpio_mode = pwm_gpio_mode;
    g_status.bls_en = bls_en;
    g_status.bls_con0 = bls_con0;
    g_status.bls_con1 = bls_con1;
    g_status.bls_debug = bls_debug;
    g_status.disp_pwm_con0 = disp_pwm_con0;
    g_status.disp_pwm_con1 = disp_pwm_con1;
    g_status.pwm_gpio_data = pwm_gpio_data;
}

void mt6592_bootstatus_set_power(uint32_t pwrap_status, uint32_t pmic_cid, uint32_t ldo_status0,
                                 uint32_t ldo_status1, uint32_t vio28_con0, uint32_t vgp1_con7,
                                 uint32_t vgp1_con28, uint32_t vio18_con49) {
    g_status.pmic_pwrap_status = pwrap_status;
    g_status.pmic_cid = pmic_cid;
    g_status.pmic_ldo_status0 = ldo_status0;
    g_status.pmic_ldo_status1 = ldo_status1;
    g_status.pmic_vio28_con0 = vio28_con0;
    g_status.pmic_vgp1_con7 = vgp1_con7;
    g_status.pmic_vgp1_con28 = vgp1_con28;
    g_status.pmic_vio18_con49 = vio18_con49;
}

void mt6592_bootstatus_set_error(uint32_t error) {
    g_status.last_error = error;
}

int mt6592_bootstatus_flush(void) {
    zero_bytes(g_status_sector, sizeof(g_status_sector));
    copy_bytes(g_status_sector, (const uint8_t*)&g_status, sizeof(g_status));
    
    // Write out tracking sector to MMC
    return mt6592_emmc_write_user(MT6592_BOOT_STATUS_OFFSET, g_status_sector, sizeof(g_status_sector));
}

int mt6592_bootstatus_publish_flash_pending(void) {
    mt6592_bootstatus_init();
    g_status.flags |= MT6592_BOOT_STATUS_FLAG_WRITTEN_BY_FLASH;
    
    // FIX: Force flush to flash block storage so it doesn't get lost on reset/handoff
    return mt6592_bootstatus_flush();
}
