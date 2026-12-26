#include <stdint.h>

#include "feed_lz4.h"
#include "feed_usb.h"
#include "mt6592_bootstatus.h"
#include "mt6592_msdc.h"
#include "mt6592_uart.h"
#include "stage1.h"

enum {
    FRAME_HEADER_SIZE = 20u,
    FRAME_VERSION = 1u,
    FRAME_HELLO = 0x0001u,
    FRAME_START = 0x0002u,
    FRAME_DATA = 0x0003u,
    FRAME_FINISH = 0x0004u,
    FRAME_READ = 0x0005u,
    FRAME_REBOOT = 0x0006u,
    FRAME_RUN_STAGE1 = 0x0007u,
    FRAME_DATA_LZ4 = 0x0009u,
    FRAME_REBOOT_NORMAL = 0x000au,
    FRAME_USER_CAPACITY = 0x000bu,
    FRAME_USB_SWITCH = 0x000cu,
    FEED_CAP_LZ4 = 1u << 16,
    FEED_CAP_REBOOT_NORMAL = 1u << 17,
    FEED_CAP_USB_SWITCH = 1u << 18,
    FEED_USB_ACTIVE = 1u << 19,
    FEED_USB_HIGH_SPEED = 1u << 20,
    USB_TOKEN_SIZE = 16u,
    FRAME_ACK = 0x8001u,
    FRAME_DONE = 0x8002u,
    FRAME_LOG = 0x8003u,
    FRAME_PROGRESS = 0x8004u,
    FRAME_READ_DATA = 0x8005u,
    FRAME_STAGE1_STATUS = 0x8006u,
    FRAME_USER_CAPACITY_DATA = 0x8007u,
    FRAME_ERROR = 0x80ffu,
    MAX_FEED_CHUNK = 64u * 1024u,
    MAX_FRAME_PAYLOAD = MAX_FEED_CHUNK + 16u,
    EMMC_BLOCK_SIZE = 512u,
};

enum {
    FLASH_OK = 0,
    FLASH_ERR_FRAME = 0x1001u,
    FLASH_ERR_START = 0x1002u,
    FLASH_ERR_SEQUENCE = 0x1003u,
    FLASH_ERR_MSDC = 0x1004u,
    FLASH_ERR_UNSUPPORTED = 0x1005u,
    FLASH_ERR_BOOT = 0x1006u,
    FEED_FLAG_BOOT_AFTER_FLASH = 1u << 0,
    FEED_FLAG_REBOOT_AFTER_FLASH = 1u << 1,
    FEED_FLAG_ENABLE_BOOT1 = 1u << 2,
    FEED_FLAG_SPARSE_STREAM = 1u << 3,
    FEED_FLAG_BOOT_STATUS = 1u << 4,
    BOOT_SECTOR_SIZE = 512u,
    BOOT_MAX_PAGE_SIZE = 16384u,
    BOOT_MAX_COMPONENT_SIZE = 32u * 1024u * 1024u,
    BOOT_RAM_BASE = 0x10000000u,
    BOOT_RAM_LIMIT = 0x20000000u,
};

// An interrupted transaction still blocks normal reboot until a new START.
enum { FEED_IDLE, FEED_WRITING, FEED_INTERRUPTED };

typedef int (*usb_data_fn)(void*, uint32_t);
typedef int (*usb_flush_fn)(void);
typedef void (*usb_response_fn)(int, int, int);

extern uint8_t __bss_start;
extern uint8_t __bss_end;


static _Alignas(4) uint8_t g_frame_payload[MAX_FRAME_PAYLOAD + (MAX_FEED_CHUNK >> 8) + 32u];
static uint8_t g_usb_token[USB_TOKEN_SIZE];
static uint32_t g_usb_active;
static usb_data_fn g_usb_get;
static usb_data_fn g_usb_put;
static usb_flush_fn g_usb_flush;
static uint64_t g_target_start;
static uint64_t g_image_size;
static uint64_t g_transfer_len;
static uint64_t g_next_stream_offset;
static uint32_t g_emmc_part;
static uint32_t g_start_flags;
static uint32_t g_started;

static void mt6592_watchdog_disable(void) {
    *(volatile uint32_t*)(uintptr_t)0x10007000u = 0x22000064u;
    *(volatile uint32_t*)(uintptr_t)0x10000500u = 0x22000000u;
}

static int mt6592_clear_usbdl_flag(void) {
    volatile uint32_t* misc_lock = (volatile uint32_t*)(uintptr_t)0x10002050u;
    volatile uint32_t* reset_ctl = (volatile uint32_t*)(uintptr_t)0x10002058u;
    volatile uint32_t* usbdl = (volatile uint32_t*)(uintptr_t)0x10002030u;
    *misc_lock = 0xad98u;
    *reset_ctl &= ~1u;
    *misc_lock = 0u;
    *usbdl = 0u;
    __asm__ volatile("dsb sy" ::: "memory");
    return (*usbdl & 1u) == 0u && (*reset_ctl & 1u) == 0u;
}

static void mt6592_set_brom_usbdl_flag(void) {
    volatile uint32_t* misc_lock = (volatile uint32_t*)(uintptr_t)0x10002050u;
    volatile uint32_t* reset_ctl = (volatile uint32_t*)(uintptr_t)0x10002058u;
    volatile uint32_t* usbdl = (volatile uint32_t*)(uintptr_t)0x10002030u;
    *misc_lock = 0xad98u;
    *reset_ctl = *reset_ctl | 1u;
    *misc_lock = 0u;
    *usbdl = 0x444cfffdu;
}

static __attribute__((noreturn)) void mt6592_watchdog_reboot(void) {
    volatile uint32_t* wdt = (volatile uint32_t*)(uintptr_t)0x10007000u;
    __asm__ volatile("dsb sy" ::: "memory");
    wdt[8u / 4u] = 0x1971u;
    wdt[0u / 4u] = 0x22000014u;
    wdt[0x14u / 4u] = 0x1209u;
    for (;;) {
    }
}

static void memzero(void* ptr, uint32_t len) {
    uint8_t* p = (uint8_t*)ptr;
    while (len--) *p++ = 0;
}

static uint32_t str_len(const char* s) {
    uint32_t n = 0;
    while (s && s[n]) ++n;
    return n;
}

static void copy_bytes(uint8_t* dst, const uint8_t* src, uint32_t len) {
    while (len--) *dst++ = *src++;
}

static uint16_t get_le16(const uint8_t* p) {
    return (uint16_t)p[0] | ((uint16_t)p[1] << 8);
}

static uint32_t get_le32(const uint8_t* p) {
    return (uint32_t)p[0] | ((uint32_t)p[1] << 8) | ((uint32_t)p[2] << 16) | ((uint32_t)p[3] << 24);
}

static uint64_t get_le64(const uint8_t* p) {
    return (uint64_t)get_le32(p) | ((uint64_t)get_le32(p + 4) << 32);
}

static void put_le16(uint8_t* p, uint16_t v) {
    p[0] = (uint8_t)v;
    p[1] = (uint8_t)(v >> 8);
}

static void put_le32(uint8_t* p, uint32_t v) {
    p[0] = (uint8_t)v;
    p[1] = (uint8_t)(v >> 8);
    p[2] = (uint8_t)(v >> 16);
    p[3] = (uint8_t)(v >> 24);
}

static void put_le64(uint8_t* p, uint64_t v) {
    put_le32(p, (uint32_t)v);
    put_le32(p + 4, (uint32_t)(v >> 32));
}

// Generate the slicing-by-four tables in SRAM once. Keep both the wire
// CRC and the independent CRC of the uncompressed data.
static uint32_t crc_table[4][256];

static void crc32_init(void) {
    for (unsigned i = 0; i < 256; i++) {
        uint32_t c = i;
        for (unsigned j = 0; j < 4; j++) {
            for (unsigned bit = 0; bit < 8; bit++)
                c = (c >> 1) ^ ((c & 1u) ? 0xedb88320u : 0);
            crc_table[j][i] = c;
        }
    }
}

static uint32_t crc32_ieee(const uint8_t* data, uint32_t len) {
    typedef uint32_t word __attribute__((may_alias));
    uint32_t crc = 0xffffffffu;
    while (len && ((uintptr_t)data & 3u)) {
        crc = (crc >> 8) ^ crc_table[0][(crc ^ *data++) & 255];
        len--;
    }
    while (len >= 4) {
        crc ^= *(const word*)data;
        crc = crc_table[3][crc & 255] ^ crc_table[2][(crc >> 8) & 255] ^
              crc_table[1][(crc >> 16) & 255] ^ crc_table[0][crc >> 24];
        data += 4;
        len -= 4;
    }
    while (len--) crc = (crc >> 8) ^ crc_table[0][(crc ^ *data++) & 255];
    return ~crc;
}

static void usb_init(void) {
    volatile uint32_t* usbdl = (volatile uint32_t*)(uintptr_t)0x0000a564u;
    uint32_t control = usbdl[0];
    if (control) {
        *(volatile uint32_t*)(uintptr_t)(control + 8u) = usbdl[2];
    }
    g_usb_get = (usb_data_fn)(uintptr_t)usbdl[1];
    g_usb_put = (usb_data_fn)(uintptr_t)usbdl[2];
    g_usb_flush = (usb_flush_fn)(uintptr_t)usbdl[3];

    ((usb_response_fn)(uintptr_t)0x0000535du)(1, 0, 1);
}

/* Re-establish the BROM usbdl VCOM callbacks after heavy display clock/DSI
 * changes in the live stage1 path. Some boards drop the "configured" state
 * on the host after MMSYS/DSI programming unless we poke the response hook
 * again.
 *
 * We refresh the function pointers from the BROM vector table (still valid
 * in SRAM) and re-ack. This is the 1:1 equivalent of what early DA code does
 * after clock setup in the reference flows. */
static void usb_reinit_for_vcom(void) {
    volatile uint32_t* usbdl = (volatile uint32_t*)(uintptr_t)0x0000a564u;
    uint32_t control = usbdl[0];
    if (control) {
        *(volatile uint32_t*)(uintptr_t)(control + 8u) = usbdl[2];
    }
    g_usb_get = (usb_data_fn)(uintptr_t)usbdl[1];
    g_usb_put = (usb_data_fn)(uintptr_t)usbdl[2];
    g_usb_flush = (usb_flush_fn)(uintptr_t)usbdl[3];

    /* Re-ack to keep the download session configured on the host. */
    ((usb_response_fn)(uintptr_t)0x0000535du)(1, 0, 1);
}

static int usb_read_exact(void* data, uint32_t len) {
    if (g_usb_active) return feed_usb_read(data, len);
    (void)g_usb_get(data, len);
    return 1;
}

static void usb_write_exact(const void* data, uint32_t len) {
    if (len != 0) {
        (void)g_usb_put((void*)(uintptr_t)data, len);
    }
    (void)g_usb_flush();
}

static void send_frame(uint16_t type, uint32_t seq, const uint8_t* payload, uint32_t payload_len) {
    uint8_t header[FRAME_HEADER_SIZE];
    header[0] = 'M';
    header[1] = '7';
    header[2] = 'F';
    header[3] = '1';
    put_le16(header + 4, FRAME_VERSION);
    put_le16(header + 6, type);
    put_le32(header + 8, seq);
    put_le32(header + 12, payload_len);
    put_le32(header + 16, crc32_ieee(payload, payload_len));
    if (g_usb_active) {
        feed_usb_reply(header, FRAME_HEADER_SIZE, payload, payload_len);
    } else {
        usb_write_exact(header, FRAME_HEADER_SIZE);
        usb_write_exact(payload, payload_len);
    }
}

static void send_status(uint16_t type, uint32_t seq, uint32_t status, const char* message) {
    uint8_t payload[132];
    uint32_t msg_len = str_len(message);
    if (msg_len > sizeof(payload) - 5u) msg_len = sizeof(payload) - 5u;
    put_le32(payload, status);
    copy_bytes(payload + 4, (const uint8_t*)message, msg_len);
    payload[4 + msg_len] = 0;
    send_frame(type, seq, payload, 5u + msg_len);
}

static void send_log(const char* message) {
    send_frame(FRAME_LOG, 0, (const uint8_t*)message, str_len(message));
}

static void send_hello(uint32_t seq) {
    const char name[] = "MVIIFlash MT6592 USER PIO";
    uint8_t payload[12 + sizeof(name) + USB_TOKEN_SIZE];
    uint32_t flags = FEED_CAP_LZ4 | FEED_CAP_REBOOT_NORMAL | FEED_CAP_USB_SWITCH;
    uint32_t len = 12 + sizeof(name);
    if (g_usb_active) {
        flags |= FEED_USB_ACTIVE;
        if (feed_usb_high_speed()) flags |= FEED_USB_HIGH_SPEED;
        copy_bytes(payload + len, g_usb_token, USB_TOKEN_SIZE);
        len += USB_TOKEN_SIZE;
    }
    put_le32(payload, MAX_FEED_CHUNK);
    put_le32(payload + 4, EMMC_BLOCK_SIZE);
    put_le32(payload + 8, flags);
    copy_bytes(payload + 12, (const uint8_t*)name, sizeof(name));
    send_frame(FRAME_HELLO, seq, payload, len);
}

static char* append_text(char* out, char* end, const char* text) {
    while (out + 1 < end && text && *text) {
        *out++ = *text++;
    }
    return out;
}

static char* append_hex32(char* out, char* end, uint32_t value) {
    static const char hex[] = "0123456789abcdef";
    out = append_text(out, end, "0x");
    for (int shift = 28; shift >= 0 && out + 1 < end; shift -= 4) {
        *out++ = hex[(value >> (uint32_t)shift) & 0xfu];
    }
    return out;
}

struct frame {
    uint16_t type;
    uint32_t seq;
    uint32_t len;
};

// Leave room to expand LZ4 blocks in place. Align the incoming wire data
// for word transfers even if the compressed block ends on an odd byte.
static uint8_t* frame_buffer(uint16_t type, uint32_t len) {
    if (type == FRAME_DATA_LZ4)
        return g_frame_payload + ((sizeof(g_frame_payload) - len) & ~3u);
    return g_frame_payload;
}

static int read_frame(struct frame* out) {
    static const uint8_t magic[4] = {'M', '7', 'F', '1'};
    uint8_t b = 0;
    uint8_t header[FRAME_HEADER_SIZE];
    uint32_t matched = 0;
    uint32_t len;
    uint32_t want_crc;
    uint32_t got_crc;

    for (;;) {
        if (!usb_read_exact(&b, 1)) return -4;
        if (b == magic[matched]) {
            ++matched;
            if (matched == 4u) break;
        } else {
            matched = (b == magic[0]) ? 1u : 0u;
        }
    }
    header[0] = magic[0];
    header[1] = magic[1];
    header[2] = magic[2];
    header[3] = magic[3];
    if (!usb_read_exact(header + 4, FRAME_HEADER_SIZE - 4u)) return -4;

    if (get_le16(header + 4) != FRAME_VERSION) return -1;
    out->type = get_le16(header + 6);
    out->seq = get_le32(header + 8);
    len = get_le32(header + 12);
    want_crc = get_le32(header + 16);
    if (len > MAX_FRAME_PAYLOAD) return -2;
    uint8_t* body = frame_buffer(out->type, len);
    if (len && !usb_read_exact(body, len)) return -4;
    got_crc = crc32_ieee(body, len);
    if (got_crc != want_crc) return -3;
    out->len = len;
    return 0;
}

static void handle_usb_switch(const struct frame *f) {
    if (g_started || g_usb_active || f->len != USB_TOKEN_SIZE) {
        send_status(FRAME_ERROR, f->seq, FLASH_ERR_SEQUENCE, "invalid USB handover");
        return;
    }
    copy_bytes(g_usb_token, g_frame_payload, USB_TOKEN_SIZE);
    send_status(FRAME_ACK, f->seq, FLASH_OK, "");
    feed_usb_attach();
    g_usb_active = 1;
}

static void report_msdc_error(uint32_t seq, int err, const char* prefix) {
    char message[256];
    char* out = message;
    char* end = message + sizeof(message);
    const mt6592_msdc_diag_t* diag = mt6592_msdc_diag();

    out = append_text(out, end, prefix);
    out = append_text(out, end, " err=");
    out = append_hex32(out, end, (uint32_t)err);
    out = append_text(out, end, " st=");
    out = append_hex32(out, end, diag->stage);
    out = append_text(out, end, " cmd=");
    out = append_hex32(out, end, diag->cmd);
    out = append_text(out, end, " arg=");
    out = append_hex32(out, end, diag->arg);
    out = append_text(out, end, " int=");
    out = append_hex32(out, end, diag->status);
    out = append_text(out, end, " resp=");
    out = append_hex32(out, end, diag->resp);
    out = append_text(out, end, " cfg=");
    out = append_hex32(out, end, diag->cfg);
    out = append_text(out, end, " clk=");
    out = append_hex32(out, end, diag->clk_cfg2);
    out = append_text(out, end, "/");
    out = append_hex32(out, end, diag->peri_sta);
    out = append_text(out, end, " pll=");
    out = append_hex32(out, end, diag->pll_con0);
    out = append_text(out, end, "/");
    out = append_hex32(out, end, diag->pll_pwr);
    out = append_text(out, end, " gpio=");
    out = append_hex32(out, end, diag->gpio_clk);
    out = append_text(out, end, "/");
    out = append_hex32(out, end, diag->gpio_cmd);
    out = append_text(out, end, "/");
    out = append_hex32(out, end, diag->gpio_dat);
    if (out >= end) out = end - 1;
    *out = 0;

    mt6592_uart_puts(message);
    mt6592_uart_puts("\n");
    send_log(message);
    send_status(FRAME_ERROR, seq, FLASH_ERR_MSDC, message);
}

static int feed_part_is_supported(uint32_t part) {
    return part == MT6592_EMMC_USER_PART || part == MT6592_EMMC_BOOT1_PART || part == MT6592_EMMC_BOOT2_PART ||
           part == 0u;
}

static void handle_start(const struct frame* f) {
    uint32_t part;
    uint32_t block_size;
    uint32_t chunk_size;
    int err;

    if (f->len < 72u) {
        send_status(FRAME_ERROR, f->seq, FLASH_ERR_START, "START payload is truncated");
        return;
    }

    g_target_start = get_le64(g_frame_payload);
    g_image_size = get_le64(g_frame_payload + 8);
    g_transfer_len = get_le64(g_frame_payload + 16);
    part = get_le32(g_frame_payload + 24);
    block_size = get_le32(g_frame_payload + 28);
    chunk_size = get_le32(g_frame_payload + 32);
    g_started = FEED_IDLE;
    g_start_flags = get_le32(g_frame_payload + 36);
    if ((g_start_flags & FEED_FLAG_BOOT_AFTER_FLASH) != 0) {
        send_status(FRAME_ERROR, f->seq, FLASH_ERR_UNSUPPORTED, "DRAM handoff during flashing is disabled");
        return;
    }

    if (!feed_part_is_supported(part)) {
        send_status(FRAME_ERROR, f->seq, FLASH_ERR_UNSUPPORTED, "MVIIFlash supports EMMC USER/BOOT1/BOOT2 only");
        return;
    }
    if (block_size != EMMC_BLOCK_SIZE || chunk_size < EMMC_BLOCK_SIZE || chunk_size > MAX_FEED_CHUNK ||
        (chunk_size & (EMMC_BLOCK_SIZE - 1u)) != 0) {
        send_status(FRAME_ERROR, f->seq, FLASH_ERR_START, "START block/chunk geometry is invalid");
        return;
    }
    if ((g_target_start & (uint64_t)(EMMC_BLOCK_SIZE - 1u)) != 0 ||
        (g_transfer_len & (uint64_t)(EMMC_BLOCK_SIZE - 1u)) != 0) {
        send_status(FRAME_ERROR, f->seq, FLASH_ERR_START, "START offset/length must be 512-byte aligned");
        return;
    }
    if (g_image_size == 0 || g_image_size > g_transfer_len) {
        send_status(FRAME_ERROR, f->seq, FLASH_ERR_START, "START image length is invalid");
        return;
    }

    mt6592_watchdog_disable();
    err = mt6592_emmc_user_init();
    if (err != MT6592_MSDC_OK) {
        report_msdc_error(f->seq, err, "MSDC/eMMC init failed");
        return;
    }

    g_next_stream_offset = 0;
    g_emmc_part = part;
    g_started = FEED_WRITING;
    send_status(FRAME_ACK, f->seq, FLASH_OK, "eMMC ready");
}

static void handle_data(const struct frame* f) {
    uint64_t target;
    uint64_t stream;
    uint32_t data_len;
    uint32_t sparse;
    int err;

    if (g_started != FEED_WRITING) {
        send_status(FRAME_ERROR, f->seq, FLASH_ERR_SEQUENCE, "DATA before START");
        return;
    }
    if (f->len < 16u) {
        send_status(FRAME_ERROR, f->seq, FLASH_ERR_FRAME, "DATA payload is truncated");
        return;
    }

    target = get_le64(g_frame_payload);
    stream = get_le64(g_frame_payload + 8);
    data_len = f->len - 16u;
    sparse = (g_start_flags & FEED_FLAG_SPARSE_STREAM) != 0;

    if ((!sparse && stream != g_next_stream_offset) || (sparse && stream < g_next_stream_offset) ||
        target != g_target_start + stream || stream + data_len > g_transfer_len) {
        send_status(FRAME_ERROR, f->seq, FLASH_ERR_SEQUENCE, "DATA offset sequence mismatch");
        return;
    }
    if ((data_len & (EMMC_BLOCK_SIZE - 1u)) != 0) {
        send_status(FRAME_ERROR, f->seq, FLASH_ERR_FRAME, "DATA length must be 512-byte aligned");
        return;
    }

    mt6592_watchdog_disable();
    if (data_len != 0u) {
        err = mt6592_emmc_write_part(g_emmc_part, target, g_frame_payload + 16u, data_len);
        if (err != MT6592_MSDC_OK) {
            report_msdc_error(f->seq, err, "eMMC block write failed");
            return;
        }
    }
    mt6592_watchdog_disable();

    if (sparse) {
        g_next_stream_offset = stream + data_len;
    } else {
        g_next_stream_offset += data_len;
    }
    send_status(FRAME_ACK, f->seq, FLASH_OK, "");
}

static void handle_compressed_data(struct frame* f) {
    if (g_started != FEED_WRITING || f->len <= 24u) goto invalid;
    const uint8_t *body = frame_buffer(f->type, f->len);
    uint32_t size = get_le32(body + 16);
    uint32_t crc = get_le32(body + 20);
    uint32_t packed = f->len - 24u;
    if (!size || size > MAX_FEED_CHUNK || size % EMMC_BLOCK_SIZE || packed >= size)
        goto invalid;
    copy_bytes(g_frame_payload, body, 16);
    if (!feed_lz4_decode(g_frame_payload + 16, size, body + 24, body + f->len) ||
        crc32_ieee(g_frame_payload + 16, size) != crc) goto invalid;
    f->len = 16u + size;
    handle_data(f);
    return;
invalid:
    send_status(FRAME_ERROR, f->seq, FLASH_ERR_FRAME, "invalid compressed DATA");
}

static int should_write_boot_status_for_reboot(void) {
    return (g_start_flags & FEED_FLAG_BOOT_STATUS) != 0u && g_emmc_part == MT6592_EMMC_USER_PART;
}

static void handle_finish(const struct frame* f) {
    uint64_t expected;
    int err;
    if (f->len < 8u) {
        send_status(FRAME_ERROR, f->seq, FLASH_ERR_FRAME, "FINISH payload is truncated");
        return;
    }
    expected = get_le64(g_frame_payload);
    if (g_started != FEED_WRITING || expected != g_transfer_len || g_next_stream_offset != g_transfer_len) {
        send_status(FRAME_ERROR, f->seq, FLASH_ERR_SEQUENCE, "FINISH length mismatch");
        return;
    }
    if ((g_start_flags & FEED_FLAG_ENABLE_BOOT1) != 0) {
        send_log("enabling eMMC BOOT1 hardware boot partition");
        err = mt6592_emmc_enable_boot_part(MT6592_EMMC_BOOT1_PART, 1u);
        if (err != MT6592_MSDC_OK) {
            report_msdc_error(f->seq, err, "eMMC BOOT1 boot-enable failed");
            return;
        }
        send_log("eMMC BOOT1 boot partition enabled");
    }
    if ((g_start_flags & FEED_FLAG_REBOOT_AFTER_FLASH) != 0) {
        if (should_write_boot_status_for_reboot()) {
            send_log("writing MVII boot-status probe sector");
            err = mt6592_bootstatus_publish_flash_pending();
            if (err != MT6592_MSDC_OK) {
                send_log("MVII boot-status probe sector write failed; continuing reboot");
            }
        }
        send_log("clearing BROM USB-download reset flag");
        if (!mt6592_clear_usbdl_flag()) {
            send_status(FRAME_ERROR, f->seq, FLASH_ERR_BOOT, "BROM USB-download flag did not clear; flash written, reboot canceled");
            return;
        }
        send_status(FRAME_DONE, f->seq, FLASH_OK, "flash complete; rebooting");
        for (volatile uint32_t i = 0; i < 1000000u; ++i) {
        }
        mt6592_watchdog_reboot();
    }
    g_started = FEED_IDLE;
    send_status(FRAME_DONE, f->seq, FLASH_OK, "flash complete");
}

static void handle_read(const struct frame* f) {
    uint64_t offset;
    uint32_t length;
    uint32_t part;
    uint32_t block_size;
    int err;

    if (f->len < 20u) {
        send_status(FRAME_ERROR, f->seq, FLASH_ERR_FRAME, "READ payload is truncated");
        return;
    }

    offset = get_le64(g_frame_payload);
    length = get_le32(g_frame_payload + 8u);
    part = get_le32(g_frame_payload + 12u);
    block_size = get_le32(g_frame_payload + 16u);
    if (!feed_part_is_supported(part)) {
        send_status(FRAME_ERROR, f->seq, FLASH_ERR_UNSUPPORTED, "MVIIFlash supports EMMC USER/BOOT1/BOOT2 only");
        return;
    }
    if (block_size != EMMC_BLOCK_SIZE || length == 0u || length > MAX_FRAME_PAYLOAD - 12u ||
        (length & (EMMC_BLOCK_SIZE - 1u)) != 0 || (offset & (uint64_t)(EMMC_BLOCK_SIZE - 1u)) != 0) {
        send_status(FRAME_ERROR, f->seq, FLASH_ERR_FRAME, "READ offset/length geometry is invalid");
        return;
    }

    mt6592_watchdog_disable();
    err = mt6592_emmc_user_init();
    if (err != MT6592_MSDC_OK) {
        report_msdc_error(f->seq, err, "MSDC/eMMC init failed");
        return;
    }

    put_le64(g_frame_payload, offset);
    put_le32(g_frame_payload + 8u, length);
    err = mt6592_emmc_read_part(part, offset, g_frame_payload + 12u, length);
    if (err != MT6592_MSDC_OK) {
        report_msdc_error(f->seq, err, "eMMC block read failed");
        return;
    }
    send_frame(FRAME_READ_DATA, f->seq, g_frame_payload, 12u + length);
}

/* Report EXT_CSD SEC_COUNT in 512-byte sectors without starting a transfer. */
static void handle_user_capacity(const struct frame* f) {
    uint8_t payload[16];
    if (f->len != 0u) {
        send_status(FRAME_ERROR, f->seq, FLASH_ERR_FRAME, "USER_CAPACITY payload must be empty");
        return;
    }
    mt6592_watchdog_disable();
    uint64_t sectors = mt6592_emmc_user_capacity_sectors();
    put_le32(payload, sectors ? FLASH_OK : FLASH_ERR_MSDC);
    put_le32(payload + 4, EMMC_BLOCK_SIZE);
    put_le64(payload + 8, sectors);
    send_frame(FRAME_USER_CAPACITY_DATA, f->seq, payload, sizeof(payload));
}

static void handle_reboot(const struct frame* f) {
    send_log("host requested payload reset to BROM");
    mt6592_set_brom_usbdl_flag();
    send_status(FRAME_DONE, f->seq, FLASH_OK, "rebooting to BROM");
    for (volatile uint32_t i = 0; i < 1000000u; ++i) {
    }
    mt6592_watchdog_reboot();
}

/* Standalone normal reboot has no flash transaction or storage operations.
 * Keep FRAME_REBOOT's established recovery-to-BROM meaning unchanged. */
static void handle_reboot_normal(const struct frame* f) {
    if (f->len != 0u) {
        send_status(FRAME_ERROR, f->seq, FLASH_ERR_FRAME, "normal reboot payload must be empty");
        return;
    }
    if (g_started == FEED_INTERRUPTED || (g_started && g_next_stream_offset != g_transfer_len)) {
        send_status(FRAME_ERROR, f->seq, FLASH_ERR_SEQUENCE, "unfinished flash transfer; normal reboot refused");
        return;
    }
    if (!mt6592_clear_usbdl_flag()) {
        send_status(FRAME_ERROR, f->seq, FLASH_ERR_BOOT, "USB-download flag did not clear; normal reboot canceled");
        return;
    }
    send_status(FRAME_DONE, f->seq, FLASH_OK, "normal reboot requested; no storage write");
    for (volatile uint32_t i = 0; i < 1000000u; ++i) {
    }
    mt6592_watchdog_reboot();
}

static uint32_t g_stage1_stream_seq;

/* Breadcrumb sink that streams stage1 progress to the host over the live VCOM
 * instead of writing eMMC, so we never drop the bridge or depend on eMMC writes.
 * Each call ships the full 512-byte status record as one M7F1 frame. */
static int stage1_usb_sink(void* ctx, const uint8_t* sector, uint32_t size, uint32_t sequence) {
    (void)ctx;
    (void)sequence;
    mt6592_watchdog_disable();
    send_frame(FRAME_STAGE1_STATUS, g_stage1_stream_seq, sector, size);
    return 0;
}

/* Run the stage1 display bring-up in-process. The payload command loop resumes
 * afterwards, so the host keeps the same connection for further reads/runs. */
static void handle_run_stage1(const struct frame* f) {
    if (g_usb_active) {
        send_status(FRAME_ERROR, f->seq, FLASH_ERR_UNSUPPORTED, "stage1 requires ROM USB");
        return;
    }
    g_stage1_stream_seq = f->seq;
    send_log("running stage1 display bring-up in-payload; VCOM stays up");
    mt6592_watchdog_disable();
    mvii_arm_stage1_set_sink(stage1_usb_sink, 0);
    usb_reinit_for_vcom(); /* before heavy display work */
    mvii_arm_stage1_run(0u, 0u, 0u, 0u);
    /* After the full OVL/RDMA/DSI bring-up (which reprograms clocks and
     * starts the video path), re-init the BROM USB callbacks. This keeps
     * the VCOM bridge "configured" on the host side for the remaining
     * status frames and the final DONE. */
    usb_reinit_for_vcom();
    mvii_arm_stage1_set_sink(0, 0);
    send_status(FRAME_DONE, f->seq, FLASH_OK, "stage1 run complete; payload still alive");
}

void mvii_arm_flash_stage_main(void) {
    struct frame f;

    memzero(&__bss_start, (uint32_t)(&__bss_end - &__bss_start));
    mt6592_watchdog_disable();
    mt6592_uart_init();
    mt6592_uart_puts("\nMVIIFlash MT6592 native payload\n");
    crc32_init();
    usb_init();
    send_hello(0);

    for (;;) {
        int err = read_frame(&f);
        if (err == -4) {
            if (g_started) g_started = FEED_INTERRUPTED;
            continue;
        }
        if (err != 0) {
            send_status(FRAME_ERROR, 0, FLASH_ERR_FRAME, "bad M7F1 frame");
            continue;
        }

        switch (f.type) {
            case FRAME_HELLO:
                send_hello(f.seq);
                break;
            case FRAME_USB_SWITCH:
                handle_usb_switch(&f);
                break;
            case FRAME_START:
                handle_start(&f);
                break;
            case FRAME_DATA_LZ4:
                handle_compressed_data(&f);
                break;
            case FRAME_DATA:
                handle_data(&f);
                break;
            case FRAME_FINISH:
                handle_finish(&f);
                break;
            case FRAME_READ:
                handle_read(&f);
                break;
            case FRAME_USER_CAPACITY:
                handle_user_capacity(&f);
                break;
            case FRAME_REBOOT:
                handle_reboot(&f);
                break;
            case FRAME_REBOOT_NORMAL:
                handle_reboot_normal(&f);
                break;
            case FRAME_RUN_STAGE1:
                handle_run_stage1(&f);
                break;
            default:
                send_status(FRAME_ERROR, f.seq, FLASH_ERR_FRAME, "unknown M7F1 frame");
                break;
        }
    }
}
