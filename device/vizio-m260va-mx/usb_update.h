/* SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later */
#pragma once
#include <stdint.h>

struct tv_linux {
    const uint8_t *kernel, *dtb, *initrd;
    uint32_t kernel_size, dtb_size, initrd_size;
};

int tv_linux_parse(const uint8_t *data, uint32_t bytes, struct tv_linux *out);
int tv_linux_verify(const uint8_t *file, uint32_t bytes, struct tv_linux *out);
int tv_linux_jump(const void *kernel, const void *fdt);

/* A USB block reader and an inactive firmware bank are supplied by the
 * board port. No fixed addresses for the TV's single stock NOR chip. */
struct tv_upgrade {
    void *context;
    void *media; /* Defaults to context when a board supplies both interfaces. */
    uint32_t sectors;
    int (*sector)(void *context, uint32_t lba, uint8_t *out);
    uint8_t *staging;
    uint32_t capacity;
    uint32_t running_version;
    uint32_t bank_bytes;
    int (*prepare_inactive)(void *context, uint32_t bytes);
    int (*write_inactive)(void *context, uint32_t at, const uint8_t *data, uint32_t bytes);
    int (*read_inactive)(void *context, uint32_t at, uint8_t *data, uint32_t bytes);
    /* Atomically request a trial boot. The board retains the current bank
     * until the trial image acknowledges a successful start. */
    int (*schedule_trial)(void *context, uint32_t version);
    /* Optional RAM-only handoff. Must not modify persistent storage. */
    void (*run_linux)(void *context, const struct tv_linux *image);
};

enum update_result {
    USB_UNAVAILABLE, USB_NONE, USB_INVALID, USB_OLD, USB_READY, USB_CHANGED,
    USB_FAILED, USB_RESTART, USB_RAM_READY
};

enum update_result tv_read_fat(const struct tv_upgrade *io, uint32_t *bytes);
struct tv_pending {
    uint32_t version;
    int ram_only;
    uint8_t digest[32];
};
enum update_result tv_usb_update(const struct tv_upgrade *io, struct tv_pending *pending);
