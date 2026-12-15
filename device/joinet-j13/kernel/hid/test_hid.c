// SPDX-License-Identifier: GPL-2.0-only
/* Exercise the actual USB setup callbacks with a memory-only controller. */
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "j13_fido.c"

static int files, requests, attached, reject_rx, fail_alloc, immediate_rx;
static unsigned waits, finish_at, detach_at, busy_tx;
/* Model the endpoint FIFO independently of the driver's receive cursor. */
static struct request *posted[RX_DEPTH];
static unsigned pending;
struct kobject {
    int unused;
};
static struct kobject root, node;
struct kobject *kernel_kobj = &root;

void *__kmalloc(usize length, u32 flags) {
    assert(flags == GFP_KERNEL);
    return calloc(1, length);
}
void kfree(const void *p) { free((void *)p); }
struct kobject *kobject_create_and_add(const char *name, struct kobject *parent) {
    assert(parent == kernel_kobj && !strcmp(name, MODULE_NAME));
    return &node;
}
void kobject_put(struct kobject *k) { assert(k == &node && !files); }
int sysfs_create_file(struct kobject *k, const struct attribute *a) {
    assert(k == &node && ((a == &packet && a->mode == (GAMEPAD ? 0200 : 0600)) ||
                          (a == &session && a->mode == 0400) ||
                          (!GAMEPAD && a == &progress && a->mode == 0400 && !a->store)));
    files++;
    return 0;
}
void sysfs_remove_file(struct kobject *k, const struct attribute *a) {
    assert(k == &node && (a == &packet || a == &session || (!GAMEPAD && a == &progress)));
    files--;
}

static int enable_ep(struct endpoint *ep, const u8 *descriptor) {
    assert(descriptor[0] == 7 && descriptor[1] == 5 && descriptor[3] == 3);
    assert(descriptor[2] == (ep == tx.ep ? 0x83 : ep == rx[0].ep ? 1 : 0x82));
    assert(descriptor[4] == (ep == features ? 8 : GAMEPAD ? 16 : 64));
    return 0;
}
static void done(struct endpoint *ep, int status, unsigned length) {
    struct request *r = ep->driver_data;
    assert(r && length <= r->length);
    if (ep == rx[0].ep) {
        assert(pending && posted[0] == r);
        pending--;
        memmove(posted, posted + 1, pending * sizeof(*posted));
        ep->driver_data = pending ? posted[0] : NULL;
    } else
        ep->driver_data = NULL;
    r->status = status;
    r->actual = length;
    r->complete(ep, r);
}
static int disable_ep(struct endpoint *ep) {
    while (ep->driver_data)
        done(ep, -ENODEV, 0);
    return 0;
}
static struct request *alloc_req(struct endpoint *ep, u32 flags) {
    assert(ep && flags == GFP_KERNEL);
    if (fail_alloc && !--fail_alloc)
        return NULL;
    requests++;
    return calloc(1, sizeof(struct request));
}
static void free_req(struct endpoint *ep, struct request *r) {
    assert(!ep->driver_data);
    requests--;
    free(r);
}
static int queue_req(struct endpoint *ep, struct request *r, u32 flags) {
    assert(flags == GFP_ATOMIC);
    if (ep == tx.ep && busy_tx) {
        busy_tx--;
        return -EAGAIN;
    }
    if (ep == rx[0].ep) {
        if (immediate_rx) {
            /* A packet was already waiting in the FIFO during setup. */
            assert(!active && !pending);
            immediate_rx = 0;
            memset(r->buf, 0x36, r->length);
            r->status = 0;
            r->actual = r->length;
            r->complete(ep, r);
            return 0;
        }
        if (reject_rx && !--reject_rx)
            return -ENODEV;
        assert(pending < RX_DEPTH && r->length == 64);
        for (unsigned i = 0; i < pending; i++)
            assert(posted[i] != r);
        posted[pending++] = r;
        ep->driver_data = posted[0];
        return 0;
    }
    assert(!ep->driver_data);
    ep->driver_data = r;
    return 0;
}
static const struct ep_ops ops = {.enable = enable_ep,
                                  .disable = disable_ep,
                                  .alloc = alloc_req,
                                  .free = free_req,
                                  .queue = queue_req};
static int pullup(struct gadget *g, int connected) {
    assert(g && files == (GAMEPAD ? 2 : 3));
    attached = connected;
    return 0;
}
static struct gadget_ops device_ops = {.pullup = pullup};
/* Q88 udc.ko links all ten non-control slots. Only the first seven
 * have names when the controller calls the gadget's bind callback. */
static struct endpoint pipes[] = {{.name = "ep0", .maxpacket = 64, .ops = &ops},
                                  {.name = "ep1out-bulk", .ops = &ops},
                                  {.name = "ep1in-bulk", .ops = &ops},
                                  {.name = "ep2out-bulk", .ops = &ops},
                                  {.name = "ep2in-bulk", .ops = &ops},
                                  {.name = "ep3out-bulk", .ops = &ops},
                                  {.name = "ep3in-int", .ops = &ops},
                                  {.name = "ep4in-iso", .ops = &ops},
                                  {.ops = &ops},
                                  {.ops = &ops},
                                  {.ops = &ops}};
static struct gadget mock = {.ep0 = &pipes[0], .ops = &device_ops, .speed = HIGH};
int usb_gadget_probe_driver(struct driver *d, int (*bind_device)(struct gadget *)) {
    assert(d == &fido);
    struct list *item = &mock.endpoints;
    for (usize i = 1; i < sizeof pipes / sizeof pipes[0]; i++) {
        item->next = &pipes[i].list;
        item->next->prev = item;
        item = item->next;
    }
    item->next = &mock.endpoints;
    mock.endpoints.prev = item;
    return bind_device(&mock);
}
int usb_gadget_unregister_driver(struct driver *d) {
    d->disconnect(&mock);
    d->unbind(&mock);
    attached = 0;
    return 0;
}
static int transfer(u8 type, u8 command, u16 value, u16 index, u16 len, u8 *data) {
    const struct control c = {type, command, value, index, len};
    int ret = fido.setup(&mock, &c);
    if (ret)
        return ret;
    struct request *r = mock.ep0->driver_data;
    assert(r && r->length <= len);
    if (r->length) {
        if (type & 0x80)
            memcpy(data, r->buf, r->length);
        else
            memcpy(r->buf, data, r->length);
    }
    done(mock.ep0, 0, r->length);
    return (int)r->actual;
}
static void deliver(u8 value, int status, unsigned len) {
    assert(pending);
    memset(posted[0]->buf, value, len);
    done(rx[0].ep, status, len);
}
/* Model a controller still sending the previous IN report when the next
 * write reaches sysfs. No real sleeping or hardware access in this test. */
void usleep_range(unsigned long low, unsigned long high) {
    assert(!GAMEPAD && low > 0 && low <= high && high <= 1000);
    waits++;
    if (waits == finish_at)
        done(tx.ep, 0, 64);
    if (waits == detach_at)
        fido.disconnect(&mock);
}
static void test_repeated_replies(void) {
#ifndef J13_GAMEPAD
    char data[68];
    assert(transfer(0, 9, 1, 0, 0, NULL) == 0);
    memcpy(data, &active, 4);
    waits = finish_at = 0;
    /* A 195-byte ping needs four reports. Don't let the next report
     * overwrite a buffer still owned by the controller. */
    for (unsigned i = 0; i < 12; ++i) {
        memset(data + 4, i, 64);
        if (i) {
            assert(((u8 *)tx.req->buf)[0] == i - 1);
            finish_at = waits + 2;
        }
        assert(packet.store(folder, &packet, data, 68) == 68);
        assert(tx.ep->driver_data && !memcmp(tx.req->buf, data + 4, 64));
    }
    assert(waits == 22);
    done(tx.ep, 0, 64);
    busy_tx = 2;
    assert(packet.store(folder, &packet, data, 68) == 68 && waits == 24 && !busy_tx);
    assert(packet.store(folder, &packet, data, 68) == -ETIMEDOUT);
    assert(waits == 24 + TX_RETRIES && activity == FAILED);
    done(tx.ep, 0, 64);
    assert(packet.store(folder, &packet, data, 68) == 68);
    detach_at = waits + 1;
    assert(packet.store(folder, &packet, data, 68) == -ENODEV);
    assert(!tx.ep->driver_data && !active && !pending);
    waits = finish_at = detach_at = 0;
    assert(transfer(0, 9, 1, 0, 0, NULL) == 0);
    assert(packet.store(folder, &packet, data, 68) == -ENODEV);
    memcpy(data, &active, 4);
    assert(packet.store(folder, &packet, data, 68) == 68);
    done(tx.ep, 0, 64);
#endif
}
static void test_reports(void) {
    char data[68], state[2];
    u32 id;
    assert(transfer(0, 9, 1, 0, 0, NULL) == 0);
    assert(session.show(folder, &session, (char *)&id) == 4 && id);
    assert(read_report(NULL, NULL, data) == 0);
    assert(progress.show(folder, &progress, state) == 2 && state[0] == '0');
    deliver(0, 0, 12);
    assert(read_report(NULL, NULL, data) == 0 && pending == RX_DEPTH);
    deliver(0x5a, 0, 64);
    assert(progress.show(folder, &progress, state) == 2 && state[0] == '1');
    assert(packet.show(folder, &packet, data) == 68 && !memcmp(data, &id, 4));
    assert(data[4] == 0x5a && data[67] == 0x5a);
    assert(write_report(NULL, NULL, data, 67) == -EINVAL);
    assert(packet.store(folder, &packet, data, 68) == 68 && !memcmp(tx.req->buf, data + 4, 64));
    done(tx.ep, 0, 64);
    assert(progress.show(folder, &progress, state) == 2 && state[0] == '2');
    assert(write_report(NULL, NULL, data, 68) == 68);
    deliver(0xfe, 0, 64);
    fido.disconnect(&mock);
    assert(!active && !tx.ep->driver_data && !pending);
    assert(progress.show(folder, &progress, data) == -ENODEV);
    assert(read_report(NULL, NULL, data) == -ENODEV);
    reject_rx = RX_DEPTH - 1;
    assert(transfer(0, 9, 1, 0, 0, NULL) == -ENODEV && !active && !pending);
    immediate_rx = 1;
    assert(transfer(0, 9, 1, 0, 0, NULL) == 0 && id != active);
    assert(write_report(NULL, NULL, data, 68) == -ENODEV);
    assert(pending == RX_DEPTH - 1);
    assert(read_report(NULL, NULL, data) == 68 && data[4] == 0x36);
    assert(read_report(NULL, NULL, data) == 0 && pending == RX_DEPTH);
    /* Multiple polling intervals, ring wrap and an entire CTAPHID message
     * without an intervening userspace read in each burst. */
    for (unsigned base = 0; base < 80; base += RX_DEPTH) {
        for (unsigned i = 0; i < RX_DEPTH; ++i)
            deliver(base + i, 0, 64);
        assert(!pending);
        for (unsigned i = 0; i < RX_DEPTH; ++i) {
            assert(packet.show(folder, &packet, data) == 68 && !memcmp(data, &active, 4));
            for (unsigned j = 4; j < sizeof data; ++j)
                assert((u8)data[j] == base + i);
        }
        assert(pending == RX_DEPTH && !packet.show(folder, &packet, data));
    }
    deliver(1, -ENODEV, 0);
    deliver(2, 0, 3);
    deliver(3, 0, 64);
    assert(packet.show(folder, &packet, data) == 68 && data[4] == 3);
    deliver(4, 0, 64);
    deliver(5, 0, 64);
    reject_rx = 1;
    assert(packet.show(folder, &packet, data) == 68 && data[4] == 4);
    assert(progress.show(folder, &progress, state) == 2 && state[0] == '3');
    assert(packet.show(folder, &packet, data) == 68 && data[4] == 5);
    assert(pending == RX_DEPTH && !packet.show(folder, &packet, data));
}
static void test_features(void) {
    u8 f[8] = {0};
    char buf[68] = {0};
    assert(transfer(0x21, 9, 0x300, 0, 8, f) == -EINVAL);
    assert(transfer(0x21, 9, 0x300, 1, 7, f) == -EINVAL);
    for (int i = 0; i < 10; i++) {
        f[7] = 0x80 + i;
        assert(transfer(0x21, 9, 0x300, 1, 8, f) == 8);
        assert(read_report(NULL, NULL, buf) == 16 && !memcmp(buf + 8, f, 8));
    }
    assert(transfer(0xa1, 1, 0x300, 1, 8, f) == 8 && f[7] == 0x20);
    for (int i = 0; i < 40; i++)
        buf[i + 8] = (char)i;
    assert(write_report(NULL, NULL, buf, 48) == 48);
    for (int i = 0; i < 5; i++)
        assert(transfer(0xa1, 1, 0x300, 1, 8, f) == 8 && !memcmp(f, buf + 8 + i * 8, 8));
    assert(transfer(0xa1, 1, 0x300, 1, 8, f) == 8 && !f[7]);
    assert(write_report(NULL, NULL, buf, 48) == -EINVAL);
    f[7] = 0x8f;
    assert(transfer(0x21, 9, 0x300, 1, 8, f) == 8);
    f[7] = 0x80;
    assert(transfer(0x21, 9, 0x300, 1, 8, f) == 8);
    f[7] = 0x89;
    assert(transfer(0x21, 9, 0x300, 1, 8, f) == 8);
    assert(write_report(NULL, NULL, buf, 48) == -EINVAL);
    assert(transfer(0, 9, 0, 0, 0, NULL) == 0 && head == tail && !waiting);
}
int main(void) {
    u8 b[128];
    /* Start with the complete board layout, then test missing pipes. */
    assert(init_module() == 0 && attached && files == (GAMEPAD ? 2 : 3));
    assert(tx.ep == &pipes[6] && (GAMEPAD || rx[0].ep == &pipes[1]));
    cleanup_module();
    assert(!files && !requests && !attached);
    /* Unused slots can also precede a required endpoint. */
    pipes[3].name = NULL;
    assert(init_module() == 0 && tx.ep == &pipes[6]);
    cleanup_module();
    pipes[3].name = "ep2out-bulk";
    pipes[6].name = NULL;
    assert(init_module() == -ENODEV && !attached && !requests && !files && !features);
    pipes[6].name = "ep3in-int";
    pipes[6].ops = NULL;
    assert(init_module() == -ENODEV && !attached && !requests && !files && !features);
    pipes[6].ops = &ops;
    struct ep_ops incomplete = ops;
    incomplete.free = NULL;
    pipes[6].ops = &incomplete;
    assert(init_module() == -ENODEV && !attached && !requests && !files && !features);
    pipes[6].ops = &ops;
    if (GAMEPAD) {
        assert(init_module() == 0 && attached && requests == 2 && !packet.show);
        assert(tx.ep == &pipes[6] && !features);
        assert(transfer(0x80, 6, 0x200, 0, 128, b) == 34 && b[2] == 34 && b[4] == 1 && b[13] == 1 &&
               b[31] == 16);
        assert(transfer(0x81, 6, 0x2200, 0, 128, b) == (int)sizeof report_descriptor && b[3] == 5);
        assert(transfer(0, 9, 1, 0, 0, NULL) == 0);
        assert(transfer(0xa1, 1, 0x100, 0, 15, b) == 15 && b[2] == 8);
        assert(transfer(0x21, 9, 0x300, 1, 8, b) == -EINVAL);
        char input[18] = {0};
        assert(link_show(NULL, NULL, input) == 4 && active);
        input[4] = 16; // A
        input[5] = 1;  // up
        input[10] = 42;
        assert(write_report(NULL, NULL, input, 14) == -EINVAL);
        assert(write_report(NULL, NULL, input, 18) == 18 && tx.req->length == 15);
        u8 *output = tx.req->buf;
        assert(output[0] == 1 && output[2] == 0 && output[3] == 42);
        assert(write_report(NULL, NULL, input, 18) == -EAGAIN);
        done(tx.ep, 0, 15);
        assert(transfer(0, 9, 1, 0, 0, NULL) == 0);
        assert(write_report(NULL, NULL, input, 18) == -ENODEV);
        cleanup_module();
        assert(!files && !requests && !active && !attached);
        puts("J13 simulated gamepad passed descriptors, controls and session changes");
        return 0;
    }
    pipes[1].name = NULL;
    assert(init_module() == -ENODEV && !attached && !requests && !files && !features);
    pipes[1].name = "ep1out-bulk";
    fail_alloc = 2 + RX_DEPTH;
    assert(init_module() == -ENODEV && !attached && !requests && !files);
    incomplete = ops;
    incomplete.enable = NULL;
    pipes[4].ops = &incomplete;
    assert(init_module() == 0 && !features && !has_features);
    cleanup_module();
    pipes[4].ops = &ops;
    for (int with_features = 0; with_features <= 1; with_features++) {
        pipes[4].name = with_features ? "ep2in-bulk" : NULL;
        assert(init_module() == 0 && attached && requests == 2 + RX_DEPTH);
        assert(tx.ep == &pipes[6] && rx[0].ep == &pipes[1]);
        assert(features == (with_features ? &pipes[4] : NULL));
        assert(transfer(0x80, 6, 0x100, 0, 8, b) == 8 && b[0] == 18);
        int length = with_features ? 66 : 41;
        mock.speed = HIGH;
        assert(transfer(0x80, 6, 0x200, 0, 128, b) == length && b[2] == length &&
               b[4] == 1 + with_features && b[33] == 4 && b[36] == 1 && b[40] == 4);
        mock.speed = 2;
        assert(transfer(0x80, 6, 0x200, 0, 128, b) == length && b[33] == 1);
        assert(transfer(0x80, 6, 0x700, 0, 128, b) == length && b[33] == 4);
        assert(transfer(0x81, 6, 0x2200, 0, 128, b) == (int)sizeof report_descriptor &&
               !memcmp(b, report_descriptor, sizeof report_descriptor));
        assert(transfer(0x81, 6, 0x2200, 1, 128, b) ==
               (with_features ? (int)sizeof feature_descriptor : -EINVAL));
        test_reports();
        test_repeated_replies();
        if (with_features)
            test_features();
        cleanup_module();
        assert(!files && !requests && !active && !attached);
    }
    puts("J13 simulated controller passed USB enumeration, report exchange, cancellation and "
         "reattachment");
}
