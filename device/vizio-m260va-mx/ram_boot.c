/* SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later */
/* QEMU Versatile/PB only. A FAT image, staging buffer and trial bank live
 * entirely in guest RAM. None of these addresses describe the Vizio. */
#include "usb_update.h"
#include <string.h>

enum {
    MEDIA = 0x01000000, SECTORS = 16384, STAGING = 0x01800000,
    TRIAL = 0x01c00000, BANK_SIZE = 0x00400000,
    KERNEL = 0x02000000, FDT = 0x02f00000, INITRD = 0x03000000
};

struct trial {
    uint32_t bytes, written, version;
};

void board_init(void) {}

void board_log(const char *message) {
    volatile uint32_t *uart = (volatile uint32_t *)0x101f1000;
    while (*message) {
        while (uart[6] & 32u) {}
        uart[0] = (unsigned char)*message++;
    }
    uart[0] = '\n';
}

static int sector(void *ctx, uint32_t lba, uint8_t *out) {
    (void)ctx;
    if (lba >= SECTORS) return -1;
    memcpy(out, (const uint8_t *)MEDIA + lba * 512, 512);
    return 0;
}

static int prepare(void *ctx, uint32_t bytes) {
    struct trial *bank = ctx;
    if (bytes > BANK_SIZE || bytes <= 128 || bank->bytes) return -1;
    bank->bytes = bytes;
    return 0;
}

static int stage(void *ctx, uint32_t at, const uint8_t *data, uint32_t bytes) {
    struct trial *bank = ctx;
    if (at != bank->written || bytes > bank->bytes-at) return -1;
    memcpy((uint8_t *)TRIAL + at, data, bytes);
    bank->written += bytes;
    return 0;
}

static int readback(void *ctx, uint32_t at, uint8_t *out, uint32_t bytes) {
    struct trial *bank = ctx;
    if (at || bytes != bank->written || bytes != bank->bytes) return -1;
    memcpy(out, (const void *)TRIAL, bytes);
    return 0;
}

static int schedule(void *ctx, uint32_t version) {
    struct trial *bank = ctx;
    if (bank->version || bank->written != bank->bytes) return -1;
    bank->version = version;
    return 0;
}

static void handoff(void *ctx, const struct tv_linux *image) {
    struct trial *bank = ctx;
    if (image->kernel_size > FDT-KERNEL || image->dtb_size > INITRD-FDT ||
        image->initrd_size > 0x00f00000) {
        board_log("RAM layout rejected");
        return;
    }
    if (!bank->version && !bank->bytes) board_log("Linux RAM package verified, no writes");
    else if (bank->version == 2) board_log("Linux test update verified in inactive RAM bank");
    else return;
    memcpy((void *)KERNEL, image->kernel, image->kernel_size);
    memcpy((void *)FDT, image->dtb, image->dtb_size);
    memcpy((void *)INITRD, image->initrd, image->initrd_size);
    board_log("Diamond RAM boot -> Linux ARMv5");
    tv_linux_jump((void *)KERNEL, (void *)FDT);
    board_log("Unsupported CPU state");
}

void dashboard(void) {
    struct trial bank = {0};
    struct tv_pending pending = {0};
    const struct tv_upgrade io = {
        .context = &bank, .sector = sector, .sectors = SECTORS,
        .staging = (uint8_t *)STAGING, .capacity = BANK_SIZE, .running_version = 1,
        .bank_bytes = BANK_SIZE, .prepare_inactive = prepare, .write_inactive = stage,
        .read_inactive = readback, .schedule_trial = schedule, .run_linux = handoff
    };
    enum update_result first = tv_usb_update(&io, &pending);
    if ((first != USB_RAM_READY && first != USB_READY) || bank.bytes || bank.version) {
        board_log("FAT package rejected");
        return;
    }
    /* This headless test supplies the second OK on behalf of the operator. */
    board_log("FAT package verified, simulating confirmation");
    if (tv_usb_update(&io, &pending) == USB_RESTART && first == USB_READY) {
        struct tv_linux image;
        if (!tv_linux_parse((const uint8_t *)TRIAL+128, bank.bytes-128, &image))
            handoff(&bank, &image);
    }
    board_log("Linux handoff failed");
}
