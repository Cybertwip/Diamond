#ifndef MT6592_BOOTSTATUS_H
#define MT6592_BOOTSTATUS_H

#include <stdint.h>

#include "mt6592_bootinfo.h"

enum {
    MT6592_BOOT_STATUS_MAGIC = 0x5342374du, /* M7BS */
    MT6592_BOOT_STATUS_VERSION = 3u,
    MT6592_BOOT_STATUS_SIZE = 512u,
    MT6592_BOOT_STATUS_MESSAGE_SIZE = 320u,

    MT6592_J36_LK_SLOT_OFFSET = 0x01d40000u,
    MT6592_J36_LK_SLOT_SIZE = 0x00060000u,
    MT6592_BOOT_STATUS_OFFSET = MT6592_J36_LK_SLOT_OFFSET + MT6592_J36_LK_SLOT_SIZE - MT6592_BOOT_STATUS_SIZE,

    MT6592_BOOT_STATUS_STAGE_FLASH_PENDING = 0x1001u,
    MT6592_BOOT_STATUS_STAGE_STAGE1_ENTRY = 0x1101u,
    MT6592_BOOT_STATUS_STAGE_STAGE1_STAGE2_WRAPPED = 0x1102u,
    MT6592_BOOT_STATUS_STAGE_STAGE1_STAGE2_MISSING = 0x1103u,
    MT6592_BOOT_STATUS_STAGE_STAGE1_HANDOFF = 0x1104u,
    MT6592_BOOT_STATUS_STAGE_STAGE2_ENTRY = 0x2001u,
    MT6592_BOOT_STATUS_STAGE_DISPLAY_BOUND = 0x2002u,
    MT6592_BOOT_STATUS_STAGE_DISPLAY_UNBOUND = 0x2003u,
    MT6592_BOOT_STATUS_STAGE_STORAGE_PROBED = 0x2004u,
    MT6592_BOOT_STATUS_STAGE_STORAGE_BEGIN = 0x2005u,
    MT6592_BOOT_STATUS_STAGE_STORAGE_LAYOUT_DONE = 0x2006u,
    MT6592_BOOT_STATUS_STAGE_STORAGE_READY = 0x2007u,
    MT6592_BOOT_STATUS_STAGE_STORAGE_MBR_DONE = 0x2008u,
    MT6592_BOOT_STATUS_STAGE_STORAGE_GPT_DONE = 0x2009u,
    MT6592_BOOT_STATUS_STAGE_STAGE2_HANDOFF_PENDING = 0x200au,
    MT6592_BOOT_STATUS_STAGE_STAGE2_MB2_READY = 0x200bu,
    MT6592_BOOT_STATUS_STAGE_STAGE2_HANDOFF_SPLASH = 0x200cu,
    MT6592_BOOT_STATUS_STAGE_DISPLAY_SCANOUT_BEGIN = 0x200du,
    MT6592_BOOT_STATUS_STAGE_DISPLAY_SCANOUT_STARTED = 0x200eu,
    MT6592_BOOT_STATUS_STAGE_DISPLAY_SCANOUT_FAILED = 0x200fu,
    MT6592_BOOT_STATUS_STAGE_MB2_BUILD_BEGIN = 0x2010u,
    MT6592_BOOT_STATUS_STAGE_MB2_ZEROED = 0x2011u,
    MT6592_BOOT_STATUS_STAGE_MB2_FRAMEBUFFER = 0x2012u,
    MT6592_BOOT_STATUS_STAGE_MB2_BOOT_VOLUME = 0x2013u,
    MT6592_BOOT_STATUS_STAGE_MB2_END = 0x2014u,
    MT6592_BOOT_STATUS_STAGE_MB2_TOTAL = 0x2015u,
    MT6592_BOOT_STATUS_STAGE_MB2_FRAMEBUFFER_HEADER = 0x2016u,
    MT6592_BOOT_STATUS_STAGE_MB2_FRAMEBUFFER_ADDR = 0x2017u,
    MT6592_BOOT_STATUS_STAGE_MB2_FRAMEBUFFER_GEOMETRY = 0x2018u,
    MT6592_BOOT_STATUS_STAGE_MB2_FRAMEBUFFER_FORMAT = 0x2019u,
    MT6592_BOOT_STATUS_STAGE_MB2_FRAMEBUFFER_DONE = 0x201au,
    MT6592_BOOT_STATUS_STAGE_DISPLAY_SAFE_PROFILE = 0x201bu,
    MT6592_BOOT_STATUS_STAGE_DISPLAY_COMMAND_SPLASH = 0x201cu,
    MT6592_BOOT_STATUS_STAGE_RUNTIME_HANDOFF = 0x2101u,
    MT6592_BOOT_STATUS_STAGE_RUNTIME_MISSING = 0x2102u,
    MT6592_BOOT_STATUS_STAGE_RUNTIME_RETURNED = 0x2103u,
    MT6592_BOOT_STATUS_STAGE_RUNTIME_ENTERING = 0x2104u,
    MT6592_BOOT_STATUS_STAGE_RUNTIME_ENTERED = 0x2201u,
    MT6592_BOOT_STATUS_STAGE_RUNTIME_BOOT_VOLUME = 0x2202u,
    MT6592_BOOT_STATUS_STAGE_RUNTIME_HEADLESS = 0x2203u,
    MT6592_BOOT_STATUS_STAGE_RUNTIME_HEARTBEAT = 0x2204u,
    MT6592_BOOT_STATUS_STAGE_BROM_RESET_KEY = 0x2ffeu,
    MT6592_BOOT_STATUS_STAGE_HEARTBEAT = 0x2fffu,

    MT6592_BOOT_STATUS_FLAG_FRAMEBUFFER_BOUND = 1u << 0,
    MT6592_BOOT_STATUS_FLAG_STORAGE_READY = 1u << 1,
    MT6592_BOOT_STATUS_FLAG_BOOT_VOLUME = 1u << 2,
    MT6592_BOOT_STATUS_FLAG_WRITTEN_BY_FLASH = 1u << 3,
};

typedef struct {
    uint32_t magic;
    uint32_t version;
    uint32_t record_size;
    uint32_t stage;
    uint32_t flags;
    uint32_t sequence;
    uint32_t fb_addr;
    uint32_t fb_width;
    uint32_t fb_height;
    uint32_t fb_pitch;
    uint32_t fb_bpp;
    uint32_t entry_r0;
    uint32_t entry_r1;
    uint32_t entry_r2;
    uint32_t entry_r3;
    uint32_t image_base;
    uint32_t storage_count;
    uint32_t boot_volume_present;
    uint32_t boot_volume_serial;
    uint32_t mmsys_cg_con0;
    uint32_t mmsys_cg_con1;
    uint32_t mmsys_lcm_rst_b;
    uint32_t disp_pwm_probe_base;
    uint32_t last_error;
    char message[MT6592_BOOT_STATUS_MESSAGE_SIZE];
    uint32_t bootarg_addr;
    uint32_t bootarg_size;
    uint32_t bootarg_words[6];
    uint32_t pwm_gpio_mode;
    uint32_t bls_en;
    uint32_t bls_con0;
    uint32_t bls_con1;
    uint32_t bls_debug;
    uint32_t disp_pwm_con0;
    uint32_t disp_pwm_con1;
    uint32_t pwm_gpio_data;
    uint32_t pmic_pwrap_status;
    uint32_t pmic_cid;
    uint32_t pmic_ldo_status0;
    uint32_t pmic_ldo_status1;
    uint32_t pmic_vio28_con0;
    uint32_t pmic_vgp1_con7;
    uint32_t pmic_vgp1_con28;
    uint32_t pmic_vio18_con49;
} mt6592_boot_status_t;

void mt6592_bootstatus_init(void);
void mt6592_bootstatus_set_handoff(const mt6592_boot_handoff_t* handoff);
void mt6592_bootstatus_set_image_base(uint32_t image_base);
void mt6592_bootstatus_set_framebuffer(uint32_t addr, uint32_t width, uint32_t height, uint32_t pitch, uint32_t bpp,
                                       uint32_t bound);
void mt6592_bootstatus_set_storage(uint32_t count, uint32_t boot_volume_present, uint32_t boot_volume_serial);
void mt6592_bootstatus_set_visible(uint32_t mmsys_cg_con0, uint32_t mmsys_cg_con1, uint32_t lcm_rst_b,
                                   uint32_t disp_pwm_probe_base);
void mt6592_bootstatus_set_visible_extra(uint32_t pwm_gpio_mode, uint32_t bls_en, uint32_t bls_con0,
                                         uint32_t bls_con1, uint32_t bls_debug, uint32_t disp_pwm_con0,
                                         uint32_t disp_pwm_con1, uint32_t pwm_gpio_data);
void mt6592_bootstatus_set_power(uint32_t pwrap_status, uint32_t pmic_cid, uint32_t ldo_status0,
                                 uint32_t ldo_status1, uint32_t vio28_con0, uint32_t vgp1_con7,
                                 uint32_t vgp1_con28, uint32_t vio18_con49);
void mt6592_bootstatus_set_error(uint32_t error);
int mt6592_bootstatus_flush(void);
int mt6592_bootstatus_publish_flash_pending(void);

#endif
