// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
// MT6592 MUSB peripheral for the SRAM flash loader. The ROM already owns
// a powered PHY in device mode. Keep its clocks, pinmux and VBUS policy.
#include "feed_usb.h"

#define USB8(reg)  (*(volatile uint8_t  *)(uintptr_t)(0x11200000u + (reg)))
#define USB16(reg) (*(volatile uint16_t *)(uintptr_t)(0x11200000u + (reg)))
#define USB32(reg) (*(volatile uint32_t *)(uintptr_t)(0x11200000u + (reg)))
#define FADDR      USB8(0)
#define POWER      USB8(1)
#define INTRTX     USB16(2)
#define INTRRX     USB16(4)
#define INTRUSB    USB8(10)
#define INDEX      USB8(14)
#define CSR0       USB16(0x12)
#define TXCSR      USB16(0x12)
#define RXCSR      USB16(0x16)
#define RXCOUNT    USB16(0x18)
#define FIFO(ep)   (0x20u + 4u * (ep))

enum {
    HSENAB = 0x20, HSMODE = 0x10, SOFTCONN = 0x40,
    RESET = 4, DISCONNECT = 0x20,
    RXPKTRDY = 1, TXPKTRDY = 1, EP0_SIZE = 64,
    EP0_SENTSTALL = 4, EP0_SETUPEND = 16, EP0_SERVICE_RX = 64,
    EP0_SERVICE_SETUPEND = 128, EP0_STALL = 32, EP0_TX = 2, EP0_END = 8,
};

/* Keep the download VID/PID, CDC interface numbers and tty binding. The
 * host also checks the USB port and a fresh session token across detach. */
static const uint8_t device[] = {
    18, 1, 0, 2, 2, 0, 0, EP0_SIZE, 0x8d, 0x0e, 3, 0, 1, 2, 0, 0, 0, 1
};
static const uint8_t qualifier[] = {10, 6, 0, 2, 2, 0, 0, EP0_SIZE, 1, 0};
static const uint8_t config[] = {
    9, 2, 67, 0, 2, 1, 0, 0x80, 250,
    9, 4, 0, 0, 1, 2, 2, 1, 0,
    5, 0x24, 0, 0x10, 1,
    5, 0x24, 1, 0, 1,
    4, 0x24, 2, 2,
    5, 0x24, 6, 0, 1,
    7, 5, 0x82, 3, 16, 0, 9,
    9, 4, 1, 0, 2, 10, 0, 0, 0,
    7, 5, 1, 2, 64, 0, 0,
    7, 5, 0x81, 2, 64, 0, 0,
};
_Static_assert(sizeof(config) == 67, "CDC configuration length");

static uint8_t control[sizeof(config)];
static uint8_t line[7] = {0, 0xc2, 1, 0, 0, 0, 8};
static unsigned configured, pending_address, line_out, ctrl_pos, ctrl_len;
static unsigned packet, unread, link_reset;

int feed_usb_high_speed(void) {
    return packet == 512;
}

/* Endpoint zero has its own 64 bytes. FIFO addresses are in 8-byte units.
 * Bulk IN and OUT each get two 512-byte banks for back-to-back packets. */
static void endpoints(void) {
    unsigned size = (feed_usb_high_speed() ? 6u : 3u) | 0x10u;
    INDEX = 1;
    USB8(0x62) = size;
    USB16(0x64) = 8;
    USB8(0x63) = size;
    USB16(0x66) = 136;
    USB16(0x10) = USB16(0x14) = packet;
    for (unsigned i = 0; i < 2; i++) {
        TXCSR = 0x48;  // clear toggle and flush both banks
        RXCSR = 0x90;
    }
    INDEX = 2;
    USB8(0x62) = 1;
    USB16(0x64) = 264;
    USB16(0x10) = 16;
    TXCSR = 0x48;
    INDEX = 0;
    unread = 0;
}

static int descriptor(unsigned value) {
    const uint8_t *src;
    unsigned n;
    switch (value) {
    case 0x0100: src = device; n = sizeof(device); break;
    case 0x0600: src = qualifier; n = sizeof(qualifier); break;
    case 0x0200: case 0x0700: src = config; n = sizeof(config); break;
    default: return -1;
    }
    for (unsigned i = 0; i < n; i++) control[i] = src[i];
    control[1] = value >> 8;
    if (src == config && ((value == 0x0200) == feed_usb_high_speed())) {
        control[57] = control[64] = 0;
        control[58] = control[65] = 2;
    }
    return (int)n;
}

static int setup(unsigned request, unsigned value, unsigned index, unsigned len) {
    switch (request) {
    case 0x8006: return descriptor(value);
    case 0x0005: // SET_ADDRESS takes effect after the status stage
        if (configured || value > 127 || index || len) return -1;
        pending_address = value + 1;
        return 0;
    case 0x0009:
        if (value > 1 || index || len || (value && !FADDR)) return -1;
        configured = value;
        endpoints();
        return 0;
    case 0x8008: control[0] = configured; return 1;
    case 0x8000: case 0x8100: case 0x8200:
        control[0] = control[1] = 0;
        return 2;
    case 0x810a:
        if (!configured || index > 1) return -1;
        control[0] = 0;
        return 1;
    case 0x010b: return configured && index <= 1 && !value && !len ? 0 : -1;
    case 0x0201: // CLEAR_FEATURE(ENDPOINT_HALT)
        if (!configured || value || len || (index != 1 && index != 0x81 && index != 0x82))
            return -1;
        INDEX = index & 15;
        if (index == 1) {
            RXCSR = 0x90;
            RXCSR = 0x90;
            unread = 0;
        } else {
            TXCSR = 0x48;
            TXCSR = 0x48;
        }
        INDEX = 0;
        return 0;
    case 0x2120:
        if (!configured || index || len != sizeof(line)) return -1;
        line_out = 1;
        return 0;
    case 0xa121:
        if (!configured || index) return -1;
        for (unsigned i = 0; i < sizeof(line); i++) control[i] = line[i];
        return sizeof(line);
    case 0x2122: return configured && !index && !len ? 0 : -1;
    default: return -1;
    }
}

static void service_control(void) {
    INDEX = 0;
    if (CSR0 & EP0_SENTSTALL) CSR0 = 0;
    if (CSR0 & EP0_SETUPEND) {
        CSR0 = EP0_SERVICE_SETUPEND;
        ctrl_len = line_out = pending_address = 0;
    }
    if (pending_address) {
        FADDR = pending_address - 1;
        pending_address = 0;
    }
    if (CSR0 & RXPKTRDY) {
        unsigned n = RXCOUNT & 127u;
        ctrl_pos = ctrl_len = 0;
        if (n != (line_out ? sizeof(line) : 8u)) {
            line_out = 0;
            CSR0 = EP0_SERVICE_RX | EP0_STALL;
            return;
        }
        if (line_out) {
            for (unsigned i = 0; i < n; i++) line[i] = USB8(FIFO(0));
            line_out = 0;
            CSR0 = EP0_SERVICE_RX | EP0_END;
            return;
        }
        uint8_t s[8];
        for (unsigned i = 0; i < sizeof(s); i++) s[i] = USB8(FIFO(0));
        packet = (POWER & HSMODE) ? 512 : 64;
        unsigned len = s[6] | (s[7] << 8);
        int result = setup((s[0] << 8) | s[1], s[2] | (s[3] << 8), s[4] | (s[5] << 8), len);
        if (result <= 0 || !len) {
            CSR0 = EP0_SERVICE_RX | (result < 0 ? EP0_STALL : line_out ? 0 : EP0_END);
            return;
        }
        ctrl_len = (unsigned)result < len ? (unsigned)result : len;
        CSR0 = EP0_SERVICE_RX;
    }
    if (ctrl_pos < ctrl_len && !(CSR0 & EP0_TX)) {
        unsigned n = ctrl_len - ctrl_pos;
        if (n > EP0_SIZE) n = EP0_SIZE;
        while (n--) USB8(FIFO(0)) = control[ctrl_pos++];
        CSR0 = EP0_TX | (ctrl_pos == ctrl_len ? EP0_END : 0);
    }
}

/* MTK latches events until acknowledged. A reset discards a partial frame.
 * No message, including a partially received FINISH, crosses a bus reset. */
static int poll_usb(void) {
    unsigned events = INTRUSB, tx = INTRTX, rx = INTRRX;
    if (events) INTRUSB = events;
    if (tx) INTRTX = tx;
    if (rx) INTRRX = rx;
    if (events & (RESET | DISCONNECT)) {
        FADDR = 0;
        configured = pending_address = ctrl_len = line_out = unread = 0;
        link_reset = 1;
    }
    if (tx & 1) service_control();
    INDEX = 1;
    return !(events & (RESET | DISCONNECT));
}

static void delay_us(uint32_t us) {
    volatile uint32_t *timer = (volatile uint32_t *)0x10008048u;
    uint32_t start = *timer;
    // APXGPT4 may still be stopped on a cold BROM entry.
    for (volatile uint32_t i = 0; i < us * 33u; i++)
        if (*timer - start >= 13u * us) break;
}

extern void feed_usb_enable_cache(void);

void feed_usb_attach(void) {
    delay_us(20000); // let the ROM's last ACK drain before removing D+
    POWER = 0;
    delay_us(150000);
    USB8(0x60) &= ~3u;
    USB16(0x82) = USB16(0x86) = 0;
    USB32(0xa4) = 0;
    USB8(15) = INDEX = FADDR = 0;
    INTRUSB = INTRUSB;
    INTRTX = INTRTX;
    INTRRX = INTRRX;
    USB16(6) = 7;
    USB16(8) = 2;
    USB8(11) = 0x27;
    feed_usb_enable_cache();
    POWER = HSENAB | SOFTCONN;
}

// Access RAM and the bulk FIFO a word at a time on the data path. The
// byte prefix/tail handles unaligned control frames and compressed blocks.
typedef uint32_t word __attribute__((may_alias));

int feed_usb_read(uint8_t *dst, uint32_t length) {
    while (length) {
        while (!unread) {
            // A reset seen while transmitting also aborts the transaction.
            if (link_reset || !poll_usb()) {
                link_reset = 0;
                return 0;
            }
            if (!configured || !(RXCSR & RXPKTRDY)) continue;
            unread = RXCOUNT;
            if (unread > packet) {
                RXCSR = 0x10;
                unread = 0;
                return 0;
            }
            if (!unread) RXCSR = 0;
        }
        unsigned n = length < unread ? length : unread;
        length -= n;
        unread -= n;
        while (n && ((uintptr_t)dst & 3u)) {
            *dst++ = USB8(FIFO(1));
            n--;
        }
        while (n >= 16) {
            word a = USB32(FIFO(1)), b = USB32(FIFO(1));
            word c = USB32(FIFO(1)), d = USB32(FIFO(1));
            word *out = (word *)dst;
            out[0] = a; out[1] = b; out[2] = c; out[3] = d;
            dst += 16;
            n -= 16;
        }
        while (n >= 4) {
            *(word *)dst = USB32(FIFO(1));
            dst += 4;
            n -= 4;
        }
        while (n--) *dst++ = USB8(FIFO(1));
        if (!unread) RXCSR = 0;
    }
    return 1;
}

static void put_bytes(const uint8_t *src, unsigned n) {
    while (n && ((uintptr_t)src & 3u)) {
        USB8(FIFO(1)) = *src++;
        n--;
    }
    while (n >= 4) {
        USB32(FIFO(1)) = *(const word *)src;
        src += 4;
        n -= 4;
    }
    while (n--) USB8(FIFO(1)) = *src++;
}

void feed_usb_reply(const uint8_t *header, uint32_t header_size,
                    const uint8_t *body, uint32_t length) {
    // Coalesce the M7F1 header and body. End exact multiples with a ZLP.
    for (;;) {
        do {
            if (!poll_usb() || !configured) return;
        } while (TXCSR & TXPKTRDY);
        if (header_size) put_bytes(header, header_size);
        unsigned room = packet - header_size;
        unsigned n = length < room ? length : room;
        if (n) {
            put_bytes(body, n);
            body += n;
            length -= n;
        }
        TXCSR = TXPKTRDY;
        if (n < room) break;
        header_size = 0;
    }
    // A normal reboot may follow the final short packet immediately.
    while (TXCSR & TXPKTRDY)
        if (!poll_usb() || !configured) return;
}
