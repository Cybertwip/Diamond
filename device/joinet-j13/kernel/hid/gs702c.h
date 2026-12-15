/* SPDX-License-Identifier: GPL-2.0-only */
/*
 * Linux 3.4.0+ ARMv7 public gadget and sysfs interfaces used by the GS702C
 * Q88 #14 build only. This is not a portable kernel SDK. The packager
 * verifies the kernel, Android gadget and AOTG driver before compilation.
 * No executable code, addresses or private controller state are imported.
 */
#pragma once
typedef unsigned char u8;
typedef unsigned short u16;
typedef unsigned int u32;
typedef __SIZE_TYPE__ usize;
struct list {
    struct list *next, *prev;
};
struct endpoint;
struct request {
    void *buf;
    u32 length, dma, sg, num_sgs, num_mapped_sgs, flags;
    void (*complete)(struct endpoint *, struct request *);
    void *context;
    struct list list;
    int status;
    u32 actual;
};
struct ep_ops {
    int (*enable)(struct endpoint *, const u8 *);
    int (*disable)(struct endpoint *);
    struct request *(*alloc)(struct endpoint *, u32);
    void (*free)(struct endpoint *, struct request *);
    int (*queue)(struct endpoint *, struct request *, u32);
    int (*dequeue)(struct endpoint *, struct request *);
};
struct endpoint {
    void *driver_data;
    const char *name;
    const struct ep_ops *ops;
    struct list list;
    u16 maxpacket;
};
struct gadget;
struct gadget_ops {
    void *frame, *wakeup, *selfpowered, *session, *draw;
    int (*pullup)(struct gadget *, int);
};
struct gadget {
    const struct gadget_ops *ops;
    struct endpoint *ep0;
    struct list endpoints;
    u32 speed;
};
struct control {
    u8 type, request;
    u16 value, index, length;
} __attribute__((packed));
struct driver {
    const char *function;
    u32 max_speed;
    void (*unbind)(struct gadget *);
    int (*setup)(struct gadget *, const struct control *);
    void (*disconnect)(struct gadget *);
    void (*suspend)(struct gadget *);
    void (*resume)(struct gadget *);
    const char *name;
    void *bus, *owner;
    u32 reserved[32];
};
struct kobject;
struct attribute {
    const char *name;
    u16 mode;
    int (*show)(struct kobject *, struct attribute *, char *);
    int (*store)(struct kobject *, struct attribute *, const char *, usize);
};

#define GFP_KERNEL 0xd0
#define GFP_ATOMIC 0x20
#define EAGAIN 11
#define ENODEV 19
#define EINVAL 22
#define EOPNOTSUPP 95
#define ETIMEDOUT 110
extern void usleep_range(unsigned long, unsigned long);
extern void *__kmalloc(usize, u32);
extern void kfree(const void *);
#if __STDC_HOSTED__
#include <string.h>
#else
extern void *memcpy(void *, const void *, usize);
extern void *memset(void *, int, usize);
extern int strcmp(const char *, const char *);
#endif
extern int usb_gadget_probe_driver(struct driver *, int (*)(struct gadget *));
extern int usb_gadget_unregister_driver(struct driver *);
extern struct kobject *kernel_kobj;
extern struct kobject *kobject_create_and_add(const char *, struct kobject *);
extern void kobject_put(struct kobject *);
extern int sysfs_create_file(struct kobject *, const struct attribute *);
extern void sysfs_remove_file(struct kobject *, const struct attribute *);

#if defined(__arm__)
/* Offsets cross-checked with g_android.ko's ep autoconfiguration,
 * composite driver registration, and AOTG's request queue. */
#define CHECK_FIELD(t, f, v) _Static_assert(__builtin_offsetof(struct t, f) == (v), #t "." #f)
CHECK_FIELD(endpoint, list, 12);
CHECK_FIELD(endpoint, maxpacket, 20);
CHECK_FIELD(gadget, ep0, 4);
CHECK_FIELD(gadget, endpoints, 8);
CHECK_FIELD(gadget, speed, 16);
CHECK_FIELD(request, complete, 28);
CHECK_FIELD(request, status, 44);
CHECK_FIELD(request, actual, 48);
CHECK_FIELD(driver, setup, 12);
CHECK_FIELD(driver, owner, 36);
CHECK_FIELD(attribute, show, 8);
CHECK_FIELD(ep_ops, queue, 16);
CHECK_FIELD(gadget_ops, pullup, 20);

/* Writable Linux module record. The loader owns the opaque fields.
 * The build compares this section's size and both ELF relocations with
 * the two pinned modules. No module version overrides are used. */
struct module_record {
    u32 state;
    struct list list;
    char name[60];
    u8 opaque[116];
    int (*init)(void);
    u8 private_data[160];
    void (*exit)(void);
    u32 tail;
};
CHECK_FIELD(module_record, init, 0xbc);
CHECK_FIELD(module_record, exit, 0x160);
_Static_assert(sizeof(struct module_record) == 0x168, "GS702C module layout");
extern struct module_record __this_module;
#endif
