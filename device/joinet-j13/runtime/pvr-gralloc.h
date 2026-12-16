// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
// ARM32 KitKat ABI for the stock GS702C gralloc module. Only the prefixes
// needed to allocate and read one worker-owned color buffer are used.
#pragma once
#include <stddef.h>
#include <stdint.h>

typedef const void *buffer_handle;
struct gralloc_module;
struct alloc_device {
    uint32_t common[16];
    int (*alloc)(struct alloc_device *, int, int, int, int, buffer_handle *, int *);
};
struct module_methods {
    int (*open)(const struct gralloc_module *, const char *, struct alloc_device **);
};
struct gralloc_module {
    uint32_t tag, version;
    const char *id, *name, *author;
    struct module_methods *methods;
    void *dso;
    uint32_t reserved[25];
    void *register_buffer, *unregister_buffer;
    int (*lock)(const struct gralloc_module *, buffer_handle, int, int, int, int, int, void **);
    int (*unlock)(const struct gralloc_module *, buffer_handle);
};
int hw_get_module(const char *, const struct gralloc_module **);

// ANativeWindowBuffer, matching system/window.h on the tablet.
struct native_buffer {
    uint32_t magic, version;
    void *reserved[4];
    void (*inc_ref)(void *);
    void (*dec_ref)(void *);
    int width, height, stride, format, usage;
    void *padding[2];
    buffer_handle handle;
    void *reserved_proc[8];
};
_Static_assert(offsetof(struct alloc_device, alloc) == 64 &&
               offsetof(struct gralloc_module, lock) == 136 &&
               offsetof(struct native_buffer, handle) == 60 &&
               sizeof(struct native_buffer) == 96, "Expected the ARM32 gralloc ABI");

enum {
    MODULE_TAG = 0x48574d54, NATIVE_BUFFER_MAGIC = 0x5f626672,
    NATIVE_BUFFER_ANDROID = 0x3140, RGBA_8888 = 1,
    SW_READ_OFTEN = 3, HW_RENDER = 0x200
};
