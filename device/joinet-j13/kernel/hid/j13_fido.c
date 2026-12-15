/* SPDX-License-Identifier: GPL-2.0-only */
/* GS702C USB device functions. Build one profile per module to keep
 * the security key separate from the input-only touch gamepad.
 * All policy, credentials, cryptography and input stay in the native app. */
#include "gs702c.h"

enum { REPORT = 64, HIGH = 3, RX_DEPTH = 8 };
enum { IDLE, BUSY, FULL };
#ifdef J13_GAMEPAD
#include "../../../j36-ultra/tools/gamepad-reports.h"
#define report_descriptor hid_descriptor
#define MODULE_NAME "j13_pad"
#define PRODUCT "Diamond Gamepad"
enum { GAMEPAD = 1 };
_Static_assert(sizeof(struct pad_state) == 14, "touch report layout");
_Static_assert(sizeof(hid_descriptor) < 128, "setup buffer");
#else
#define MODULE_NAME "j13_fido"
#define PRODUCT "Diamond Vault"
enum { GAMEPAD = 0 };
static const u8 report_descriptor[] = {
    0x06, 0xd0, 0xf1, 0x09, 1,    0xa1, 1, 0x09, 0x20, 0x15, 0,    0x26, 0xff, 0,  0x75, 8, 0x95,
    64,   0x81, 2,    0x09, 0x21, 0x15, 0, 0x26, 0xff, 0,    0x75, 8,    0x95, 64, 0x91, 2, 0xc0};
#endif
/* Additional feature-only HID interface for variable-size slot 2
 * challenges. Endpoint zero carries feature reports in both directions. */
static const u8 feature_descriptor[] = {6,    0,    0xff, 9,    1, 0xa1, 1, 9,    2, 0x15, 0,
                                        0x26, 0xff, 0,    0x75, 8, 0x95, 8, 0xb1, 2, 0xc0};
/* Private prototype VID/PID, no keyboard interface or serial number. */
static const u8 device[] = {18, 1, 0, 2, 0, 0, 0, 64, 9, 0x12, 4, 0, 0, 1, 1, 2, 0, 1};
static const u8 qualifier[] = {10, 6, 0, 2, 0, 0, 0, 64, 1, 0};
// clang-format off
// The touch pad uses the first 34 bytes. Vault adds OUT and optional features.
static const u8 configuration[] = {
    9,2,66,0,2,1,0,0x80,100,
    9,4,0,0,GAMEPAD ? 1 : 2,3,0,0,0,
    9,0x21,0x11,1,0,1,0x22,sizeof(report_descriptor),0,
    7,5,0x83,3,GAMEPAD ? 16 : 64,0,4,
    7,5,0x01,3,64,0,4,
    9,4,1,0,1,3,0,0,0,
    9,0x21,0x11,1,0,1,0x22,sizeof(feature_descriptor),0,
    7,5,0x82,3,8,0,7
};
// clang-format on
static const char *const names[] = {"", "Diamond", PRODUCT};
static struct channel {
    struct endpoint *ep;
    struct request *req;
    u32 phase;
    u8 descriptor[7];
} ctrl, tx, rx[RX_DEPTH];
static u32 rx_next;
enum { QUIET, RECEIVED, REPLIED, FAILED };
static u32 activity;
static struct endpoint *features;
static u8 feature_ep[7];
static u32 has_features;
static struct {
    u32 round;
    u8 packet[8];
} incoming[16];
static u32 head, tail, round_id, waiting, reply_index, receiving;
static u8 reply[40];
static struct gadget *controller;
static struct kobject *folder;
static u32 generation, active;
#define get(v) __atomic_load_n(&(v), __ATOMIC_ACQUIRE)
#define put(v, x) __atomic_store_n(&(v), (x), __ATOMIC_RELEASE)

/* One producer on EP0, one consumer in Vault. Only transport framing
 * lives here. The app validates the command, CRC, PIN and user presence. */
static void feature_received(const u8 *data) {
    u32 h = get(head);
    if (h - get(tail) >= 16)
        return;
    if (data[7] == 0x80 || data[7] == 0x8f) {
        put(waiting, 0);
        put(reply_index, 5);
        put(round_id, get(round_id) + 1);
    }
    if (data[7] == 0x89)
        put(waiting, 1);
    incoming[h % 16].round = get(round_id);
    memcpy(incoming[h % 16].packet, data, 8);
    put(head, h + 1);
}
static void get_feature(u8 *data) {
    static const u8 idle[8] = {0, 1, 0, 0, 1, 2, 0, 0};
    u32 i = get(reply_index);
    if (i < 5) {
        memcpy(data, reply + 8 * i, 8);
        put(reply_index, i + 1);
    } else {
        memcpy(data, idle, 8);
        if (get(waiting))
            data[7] = 0x20;
        else if (get(head) != get(tail))
            data[7] = 0x80;
    }
}
static void complete(struct endpoint *ep, struct request *r) {
    struct channel *ch = r->context;
    if (ch == &ctrl && __atomic_exchange_n(&receiving, 0, __ATOMIC_ACQ_REL) && !r->status &&
        r->actual == 8 && get(active))
        feature_received(r->buf);
    if (!GAMEPAD && ch != &ctrl) {
        int valid = !r->status && r->actual == REPORT;
        if (valid || get(active))
            put(activity, !valid ? FAILED : ch == &tx ? REPLIED : RECEIVED);
        if (ep == rx[0].ep && valid) {
            put(ch->phase, FULL);
            return;
        }
    }
    put(ch->phase, IDLE);
}
static void release(struct channel *ch) {
    if (ch->req) {
        kfree(ch->req->buf);
        ch->ep->ops->free(ch->ep, ch->req);
    }
    ch->req = 0;
    ch->ep = 0;
}
static int prepare(struct channel *ch, struct endpoint *ep) {
    if (!ep || !ep->ops || !ep->ops->alloc || !ep->ops->free || !ep->ops->queue)
        return -ENODEV;
    ch->ep = ep;
    ch->req = ep->ops->alloc(ep, GFP_KERNEL);
    if (!ch->req)
        return -ENODEV;
    ch->req->complete = complete;
    ch->req->context = ch;
    ch->req->buf = __kmalloc(ch == &ctrl ? 128 : REPORT, GFP_KERNEL);
    if (!ch->req->buf)
        return -ENODEV;
    put(ch->phase, IDLE);
    return 0;
}
static int queue(struct channel *ch, u32 n) {
    ch->req->length = n;
    put(ch->phase, BUSY);
    int rc = ch->ep->ops->queue(ch->ep, ch->req, GFP_ATOMIC);
    if (rc < 0)
        put(ch->phase, IDLE);
    return rc;
}
static void disable_pipes(void) {
    if (get(has_features))
        features->ops->disable(features);
    put(tail, get(head));
    put(waiting, 0);
    put(reply_index, 5);
    put(receiving, 0);
    if (!GAMEPAD) {
        rx[0].ep->ops->disable(rx[0].ep);
        for (unsigned i = 0; i < RX_DEPTH; ++i)
            put(rx[i].phase, IDLE);
    }
    tx.ep->ops->disable(tx.ep);
    put(tx.phase, IDLE);
    put(activity, QUIET);
}
static void disconnect(struct gadget *g) {
    (void)g;
    if (__atomic_exchange_n(&active, 0, __ATOMIC_ACQ_REL))
        disable_pipes();
}
static int configure(struct gadget *g, u16 cfg) {
    if (cfg > 1)
        return -EINVAL;
    disconnect(g);
    if (cfg == 0)
        return 0;
    memcpy(tx.descriptor, configuration + 27, 7);
    memcpy(rx[0].descriptor, configuration + 34, 7);
    if (g->speed != HIGH)
        tx.descriptor[6] = rx[0].descriptor[6] = 1;
    if (tx.ep->ops->enable(tx.ep, tx.descriptor))
        return -ENODEV;
    if (!GAMEPAD && rx[0].ep->ops->enable(rx[0].ep, rx[0].descriptor)) {
        tx.ep->ops->disable(tx.ep);
        return -ENODEV;
    }
    if (get(has_features)) {
        memcpy(feature_ep, configuration + 59, 7);
        if (features->ops->enable(features, feature_ep)) {
            rx[0].ep->ops->disable(rx[0].ep);
            tx.ep->ops->disable(tx.ep);
            return -ENODEV;
        }
    }
    put(reply_index, 5);
    put(rx_next, 0);
    /* The host can send a report every millisecond. Keep requests posted
     * across Vault's 6 ms polling interval, including the first handshake. */
    if (!GAMEPAD) {
        for (unsigned i = 0; i < RX_DEPTH; ++i) {
            if (queue(&rx[i], REPORT) < 0) {
                disable_pipes();
                return -ENODEV;
            }
        }
    }
    /* Only publish a session once every slot belongs to the controller
     * or contains a report. An early poll must never queue a slot twice. */
    if (!++generation)
        ++generation;
    put(active, generation);
    return 0;
}
static int describe(struct gadget *g, u8 *out, u16 value) {
    u8 type = value >> 8, index = value;
    if (index && type != 3)
        return -EINVAL;
    switch (type) {
    case 1:
        memcpy(out, device, sizeof device);
        out[7] = (u8)g->ep0->maxpacket;
        return sizeof device;
    case 6:
        memcpy(out, qualifier, sizeof qualifier);
        return sizeof qualifier;
    case 2:
    case 7:
        memcpy(out, configuration, sizeof configuration);
        out[1] = type;
        if ((g->speed == HIGH) == (type == 7))
            out[33] = out[40] = 1;
        if (!get(has_features)) {
            out[2] = GAMEPAD ? 34 : 41;
            out[4] = 1;
            return out[2];
        }
        return sizeof configuration;
    case 3:
        if (!index) {
            out[0] = 4;
            out[1] = 3;
            out[2] = 9;
            out[3] = 4;
            return 4;
        }
        if (index >= sizeof names / sizeof names[0])
            return -EINVAL;
        out[1] = 3;
        unsigned n = 2;
        for (const char *s = names[index]; *s && n <= REPORT - 2; s++) {
            out[n++] = *s;
            out[n++] = 0;
        }
        out[0] = (u8)n;
        return (int)n;
    default:
        return -EOPNOTSUPP;
    }
}

static int setup(struct gadget *g, const struct control *c) {
    u8 *b = ctrl.req->buf;
    int n = 0;
    if (get(ctrl.phase) == BUSY)
        return -EAGAIN;
    if ((c->type & 31) == 1 && c->index > get(has_features))
        return -EINVAL;
    put(receiving, 0);
    switch (((unsigned)c->type << 8) | c->request) {
    case 0x8006:
        n = describe(g, b, c->value);
        break;
    case 0x8106:
        if (c->index == 1 && c->value == 0x2200) {
            n = sizeof feature_descriptor;
            memcpy(b, feature_descriptor, n);
        } else if (c->index == 1 && c->value == 0x2100) {
            n = 9;
            memcpy(b, configuration + 50, n);
        } else if (c->value == 0x2200) {
            n = sizeof report_descriptor;
            memcpy(b, report_descriptor, n);
        } else if (c->value == 0x2100) {
            n = 9;
            memcpy(b, configuration + 18, n);
        } else
            return -EOPNOTSUPP;
        break;
    case 0x8000:
    case 0x8100:
    case 0x8200:
        b[0] = 0;
        b[1] = 0;
        n = 2;
        break;
    case 0x0009:
        if (c->index || c->length)
            return -EINVAL;
        n = configure(g, c->value);
        break;
    case 0x8008:
        b[0] = !!get(active);
        n = 1;
        break;
    case 0x810a:
    case 0xa102:
        b[0] = 0;
        n = 1;
        break;
    case 0x010b:
        if (c->value || !get(active))
            return -EINVAL;
        break;
    case 0x210a:
        if (c->length)
            return -EINVAL;
        break;
    case 0xa101:
        if (GAMEPAD && get(active) && c->index == 0 && c->value == 0x0100) {
            memset(b, 0, 15);
            b[2] = 8; // neutral hat
            n = 15;
            break;
        }
        /* fall through */
    case 0x2109:
        if (!get(active) || c->index != 1 || c->value != 0x0300 || c->length != 8)
            return -EINVAL;
        if (c->request == 9) {
            if (get(head) - get(tail) >= 16)
                return -EAGAIN;
            put(receiving, 1);
        } else
            get_feature(b);
        n = 8;
        break;
    default:
        return -EOPNOTSUPP;
    }
    if (n < 0)
        return n;
    if (n > c->length)
        n = c->length;
    return queue(&ctrl, (u32)n);
}

static void unbind(struct gadget *g) {
    disconnect(g);
    controller = 0;
    features = 0;
    put(has_features, 0);
    release(&tx);
    for (unsigned i = 0; i < RX_DEPTH; ++i)
        release(&rx[i]);
    release(&ctrl);
}
static int bind(struct gadget *g) {
    struct endpoint *in = 0, *out = 0, *feature_in = 0;
    if (!g || !g->ops || !g->ops->pullup || !g->ep0 || g->ep0->maxpacket != 64)
        return -ENODEV;
    struct list *head = &g->endpoints;
    for (struct list *item = head->next; item != head; item = item->next) {
        struct endpoint *ep = (void *)((char *)item - __builtin_offsetof(struct endpoint, list));
        /* The Q88 controller links unused slots into the endpoint list. */
        if (!ep->name || !ep->ops || !ep->ops->enable || !ep->ops->disable)
            continue;
        if (!strcmp(ep->name, "ep3in-int"))
            in = ep;
        /* Q88's first OUT pipe supports DMA. Keep the interrupt descriptor
         * and leave the second pipe to the optional feature interface. */
        if (!strcmp(ep->name, "ep1out-bulk"))
            out = ep;
        if (!GAMEPAD && !strcmp(ep->name, "ep2in-bulk"))
            feature_in = ep;
    }
    if (!in || (!GAMEPAD && !out))
        return -ENODEV;
    if (prepare(&ctrl, g->ep0) || prepare(&tx, in)) {
        unbind(g);
        return -ENODEV;
    }
    for (unsigned i = 0; !GAMEPAD && i < RX_DEPTH; ++i) {
        if (prepare(&rx[i], out)) {
            unbind(g);
            return -ENODEV;
        }
    }
    features = feature_in;
    put(has_features, features != 0);
    controller = g;
    return 0;
}

/* Expose bounded reports only to the private app. An epoch travels with
 * every packet, preventing a delayed reply from crossing re-enumeration. */
static int link_show(struct kobject *k, struct attribute *a, char *b) {
    (void)k;
    (void)a;
    u32 id = get(active);
    memcpy(b, &id, sizeof id);
    return sizeof id;
}
/* Only report transfer progress to the dashboard. No report contents,
 * credential details, or interpretation of the site's decision. */
static int activity_show(struct kobject *k, struct attribute *a, char *b) {
    (void)k;
    (void)a;
    if (!get(active))
        return -ENODEV;
    b[0] = '0' + get(activity);
    b[1] = '\n';
    return 2;
}
static int read_report(struct kobject *k, struct attribute *a, char *b) {
    (void)k;
    (void)a;
    u32 id = get(active);
    if (!id)
        return -ENODEV;
    u32 t = get(tail);
    if (t != get(head)) {
        memcpy(b, &id, sizeof id);
        memcpy(b + 4, &incoming[t % 16], 12);
        put(tail, t + 1);
        return id == get(active) ? 16 : -ENODEV;
    }
    /* USB requests complete in order. Recycle each slot only after copying
     * it out. Discard short/error completions without skipping the next one. */
    for (unsigned i = 0; i < RX_DEPTH; ++i) {
        u32 next = get(rx_next);
        struct channel *slot = &rx[next];
        u32 phase = get(slot->phase);
        if (phase == BUSY)
            return 0;
        if (phase == FULL) {
            memcpy(b, &id, sizeof id);
            memcpy(b + sizeof id, slot->req->buf, REPORT);
        }
        if (get(active) != id)
            return -ENODEV;
        if (queue(slot, REPORT) < 0) {
            /* Keep the cursor on the unqueued slot for a retry. A report
             * already read from the controller must still reach Vault. */
            put(activity, FAILED);
            return phase == FULL && id == get(active) ? (int)(sizeof id + REPORT) : -ENODEV;
        }
        if (get(active) != id)
            return -ENODEV;
        put(rx_next, (next + 1) % RX_DEPTH);
        if (phase == FULL)
            return sizeof id + REPORT;
    }
    return 0;
}
#ifndef J13_GAMEPAD
/* The installed Vault uses a pollable sysfs fd. Returning EAGAIN from
 * store can put that writer to sleep indefinitely: the UDC completion
 * changes tx.phase but does not generate a sysfs write-ready event.
 * Wait only in the writer's process context, never in a USB callback. */
enum { TX_RETRIES = 64 };
static int send_fido(u32 id, const char *data) {
    for (unsigned attempt = 0;; ++attempt) {
        if (id != get(active))
            return -ENODEV;
        if (get(tx.phase) == IDLE) {
            memcpy(tx.req->buf, data, REPORT);
            if (id != get(active))
                return -ENODEV;
            int rc = queue(&tx, REPORT);
            if (rc != -EAGAIN)
                return rc;
        }
        if (attempt == TX_RETRIES)
            return -ETIMEDOUT;
        usleep_range(500, 1000);
    }
}
#endif
static int write_report(struct kobject *k, struct attribute *a, const char *b, usize n) {
    (void)k;
    (void)a;
    if (GAMEPAD ? n != 18 : (n != REPORT + sizeof(u32) && n != 8 && n != 48))
        return -EINVAL;
    u32 id;
    memcpy(&id, b, sizeof id);
    if (!id || id != get(active))
        return -ENODEV;
    if (n == 8 || n == 48) {
        u32 round;
        memcpy(&round, b + 4, 4);
        if (!get(has_features) || round != get(round_id) || !get(waiting))
            return -EINVAL;
        if (n == 48) {
            memcpy(reply, b + 8, 40);
            if (round != get(round_id) || id != get(active))
                return -ENODEV;
            put(reply_index, 0);
        }
        put(waiting, 0);
        return (int)n;
    }
#ifdef J13_GAMEPAD
    if (get(tx.phase) != IDLE)
        return -EAGAIN;
    struct pad_state pad;
    memcpy(&pad, b + sizeof id, sizeof pad);
    for (unsigned i = 0; i < 2; i++)
        if (pad.triggers[i] > 1023)
            pad.triggers[i] = 1023;
    hid_report(&pad, tx.req->buf);
    if (id != get(active))
        return -ENODEV;
    int rc = queue(&tx, 15);
#else
    int rc = send_fido(id, b + sizeof id);
    if (rc < 0 && id == get(active))
        put(activity, FAILED);
#endif
    return rc < 0 ? rc : (int)n;
}
static struct attribute session = {"session", 0400, link_show, 0};
static struct attribute progress = {"activity", 0400, activity_show, 0};
static struct attribute packet = {"packet", GAMEPAD ? 0200 : 0600, GAMEPAD ? 0 : read_report,
                                  write_report};
static struct driver fido = {
    .function = PRODUCT,
    .max_speed = HIGH,
    .unbind = unbind,
    .setup = setup,
    .disconnect = disconnect,
    .name = MODULE_NAME,
#if defined(__arm__)
    .owner = &__this_module,
#endif
};
int init_module(void) {
    int rc = usb_gadget_probe_driver(&fido, bind);
    if (rc)
        return rc;
    rc = -ENODEV;
    if (!controller)
        goto unregister;
    folder = kobject_create_and_add(MODULE_NAME, kernel_kobj);
    if (!folder)
        goto unregister;
    if (sysfs_create_file(folder, &session))
        goto drop;
    if (sysfs_create_file(folder, &packet))
        goto drop_session;
    if (!GAMEPAD && sysfs_create_file(folder, &progress))
        goto drop_packet;
    rc = controller->ops->pullup(controller, 1);
    if (!rc)
        return 0;
    if (!GAMEPAD)
        sysfs_remove_file(folder, &progress);
drop_packet:
    sysfs_remove_file(folder, &packet);
drop_session:
    sysfs_remove_file(folder, &session);
drop:
    kobject_put(folder);
unregister:
    usb_gadget_unregister_driver(&fido);
    return rc;
}
void cleanup_module(void) {
    if (!GAMEPAD)
        sysfs_remove_file(folder, &progress);
    sysfs_remove_file(folder, &packet);
    sysfs_remove_file(folder, &session);
    kobject_put(folder);
    usb_gadget_unregister_driver(&fido);
}
#if defined(__arm__)
__attribute__((section(".gnu.linkonce.this_module"), used)) struct module_record __this_module = {
    .name = MODULE_NAME, .init = init_module, .exit = cleanup_module};
__attribute__((section(".modinfo"), used)) static const char info[] =
    "license=GPL\0description=Diamond GS702C USB " PRODUCT
    " transport\0depends=\0vermagic=" J13_VERMAGIC;
#endif
