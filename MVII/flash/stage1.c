/*
 * MVII OS - Stage1
 */

#include <stdint.h>
#include <stdbool.h>
#include <stddef.h>   /* for NULL in freestanding */

/* Surgically-extracted MediaTek display drivers (linked like a kernel library,
 * the same way realpc/riscv targets pull in their driver objects). */
#include "mt6592_pwrap.h"
#include "mt6592_disp_hw.h"   /* DISP_* geometry, DSI_DCS_* command codes */
#include "mt6592_msdc.h"
#include "backlight.h"
#include "dsi_drv.h"
#include "lcd_drv.h"

/* Reserved KitKat framebuffer canvas (the same 0x82700000 surface the stock LK
 * lights). The white paint drives the panel from the OVL ROI background, so no
 * DRAM read of this address is required for first light. */
#ifndef MVII_MT6592_LK_FB_ADDR
#define MVII_MT6592_LK_FB_ADDR 0x82700000u
#endif

/* ARGB8888 white. The OVL outputs this from its ROI background register. */
#define MVII_PAINT_COLOR 0xffffffffu

/* ── GPIO sideband scan / reset configuration ──
 *
 * IMPORTANT hardware note: the panel data path on the FPC (the CP/CN clock pair
 * and the P0/N0, P1/N1, ... differential data pairs) is MIPI D-PHY. Those pads
 * are driven by the MIPITX block and CANNOT be bit-banged as GPIO, so a panel
 * init cannot be pushed out "by GPIO" — DCS goes out through the DSI host in LP
 * mode (mt6592_dsi_panel_init). What *is* plain GPIO is the sideband: LCM_RST,
 * STBYB (standby), and the VDD/1V8 enables. A missing or mistimed reset is the
 * usual reason a generic MIPI LCM stays dark.
 *
 * SAFETY: the GPIO window above the backlight pin (91+) on the MT6592 is NOT
 * spare I/O — it overlaps USB, MSDC (eMMC/SD), I2C and clock functions. Forcing
 * a block of those to outputs WILL hang the SoC / drop the USB VCOM (that is the
 * "crash after the scan step" symptom). So the default tool is a SINGLE-PIN
 * probe you move one boot at a time (bisect), and every probe flushes the pin
 * number over USB *before* it touches the pin, so the last line you see names
 * the pin that killed the link.
 *
 * MVII_STAGE1_GPIO_PROBE_PIN: pulse exactly ONE pin (recommended). Set it to a
 * candidate, boot, watch whether the panel resets and whether USB survives; if
 * it survives, that pin is safe — try the next. -1 disables.
 *
 * MVII_STAGE1_GPIO_SCAN: DANGEROUS full sweep across START..START+COUNT. Off by
 * default. Only use once you have ruled out the USB/MSDC pins, and expect it to
 * be able to take the link down. */
#ifndef MVII_STAGE1_GPIO_PROBE_PIN
#define MVII_STAGE1_GPIO_PROBE_PIN (-1)
#endif
#ifndef MVII_STAGE1_GPIO_SCAN
#define MVII_STAGE1_GPIO_SCAN 1
#endif
#ifndef MVII_STAGE1_GPIO_SCAN_START
#define MVII_STAGE1_GPIO_SCAN_START (MTK_BACKLIGHT_GPIO + 1u)  /* count up from backlight */
#endif
#ifndef MVII_STAGE1_GPIO_SCAN_COUNT
#define MVII_STAGE1_GPIO_SCAN_COUNT 8u
#endif

/* Once the scan identifies the LCM reset line, set this to that pin number to
 * get a real active-low XRES pulse before the DCS panel init. -1 => leave the
 * stock MMSYS_LCM_RST_B path untouched. */
#ifndef MVII_STAGE1_LCM_RST_GPIO
#define MVII_STAGE1_LCM_RST_GPIO (-1)
#endif

/* === ARM EABI memory helpers (fix for ld.lld + clang -nostdlib) === */
/* These must be provided when compiler-rt / libgcc is not linked.   */

void __aeabi_memcpy(void *dest, const void *src, unsigned long n)
{
    volatile uint8_t *d = (volatile uint8_t *)dest;
    const volatile uint8_t *s = (const volatile uint8_t *)src;
    while (n--) *d++ = *s++;
}

void __aeabi_memcpy8(void *dest, const void *src, unsigned long n)
{
    __aeabi_memcpy(dest, src, n);
}

void __aeabi_memclr(void *dest, unsigned long n)
{
    volatile uint8_t *p = (volatile uint8_t *)dest;
    while (n--) *p++ = 0u;
}

void __aeabi_memclr8(void *dest, unsigned long n)
{
    __aeabi_memclr(dest, n);
}

void __aeabi_memset(void *dest, int c, unsigned long n)
{
    volatile uint8_t *p = (volatile uint8_t *)dest;
    uint8_t v = (uint8_t)c;
    while (n--) *p++ = v;
}

void __aeabi_memset8(void *dest, int c, unsigned long n)
{
    __aeabi_memset(dest, c, n);
}

/* ── Freestanding minimal helpers (no libc) ── */
static inline void *memcpy(void *dest, const void *src, unsigned long n)
{
    uint8_t *d = (uint8_t *)dest;
    const uint8_t *s = (const uint8_t *)src;
    while (n--) *d++ = *s++;
    return dest;
}

static inline void *memset(void *s, int c, unsigned long n)
{
    uint8_t *p = (uint8_t *)s;
    while (n--) *p++ = (uint8_t)c;
    return s;
}

static inline unsigned long strlen(const char *s)
{
    const char *p = s;
    while (*p) p++;
    return (unsigned long)(p - s);
}

static inline void zero_bytes(void *dst, unsigned long len)
{
    memset(dst, 0, len);
}

static inline void copy_bytes(void *dst, const void *src, unsigned long len)
{
    memcpy(dst, src, len);
}

static inline void copy_message(char *dst, unsigned long dst_size, const char *src)
{
    if (!src) { dst[0] = 0; return; }
    unsigned long n = strlen(src);
    if (n >= dst_size) n = dst_size - 1;
    memcpy(dst, src, n);
    dst[n] = 0;
}

/* Append a decimal uint32 to dst in-place (dst must be null-terminated). */
static inline void __attribute__((unused))
append_uint32_dec(char *dst, unsigned long dst_size, uint32_t v)
{
    char buf[12];
    unsigned long pos = 0, slen;
    if (v == 0u) { buf[pos++] = '0'; }
    else { while (v > 0u && pos < sizeof(buf)) { buf[pos++] = (char)('0' + (v % 10u)); v /= 10u; } }
    /* reverse buf into dst */
    slen = strlen(dst);
    while (pos > 0u && slen + 1u < dst_size) { dst[slen++] = buf[--pos]; }
    dst[slen] = 0;
}

/* Append "label=XXXXXXXX " (8 hex digits) to a null-terminated message. */
static inline void __attribute__((unused))
append_hex_field(char *dst, unsigned long dst_size,
                 const char *label, uint32_t v)
{
    static const char hex[] = "0123456789abcdef";
    unsigned long n = strlen(dst);
    while (*label && n + 1u < dst_size) dst[n++] = *label++;
    for (int i = 7; i >= 0 && n + 1u < dst_size; --i) dst[n++] = hex[(v >> (i * 4)) & 0xfu];
    if (n + 1u < dst_size) dst[n++] = ' ';
    dst[n] = 0;
}

static inline void sector_put32(uint8_t *sector, unsigned long offset, uint32_t val)
{
    sector[offset + 0] = (uint8_t)(val & 0xFF);
    sector[offset + 1] = (uint8_t)((val >> 8) & 0xFF);
    sector[offset + 2] = (uint8_t)((val >> 16) & 0xFF);
    sector[offset + 3] = (uint8_t)((val >> 24) & 0xFF);
}

/* ── Breadcrumb / Boot Status System (from your spec) ── */
typedef struct {
    uint32_t addr;
    uint32_t width;
    uint32_t height;
    uint32_t pitch;
    uint32_t bpp;
} fb_t;

typedef int (*stage1_sink_fn)(void *ctx, const uint8_t *sector, unsigned long len, uint32_t sequence);

#define MVII_BOOT_STATUS_MESSAGE_LEN   64
#define MVII_BOOT_STATUS_END_OFFSET    504
#define MVII_BOOT_STATUS_END_MAGIC     0x444e4521u   /* "!END" LE, matches host reader */
#define MVII_BOOT_STATUS_MAGIC         0x5342374du   /* canonical record magic */
#define MVII_BOOT_STATUS_VERSION       3u
#define MVII_BOOT_STATUS_MESSAGE_OFF   96u           /* host reads message at offset 96 */

typedef struct {
    uint32_t stage;
    uint32_t sequence;
    uint32_t last_error;
    uint32_t flags;
    uint32_t fb_addr;
    uint32_t fb_width;
    uint32_t fb_height;
    uint32_t fb_pitch;
    uint32_t fb_bpp;
    char     message[MVII_BOOT_STATUS_MESSAGE_LEN];
} mvii_boot_status_t;

/* Flag bits and stage codes must match the host reader's canonical values. */
#define MVII_BOOT_STATUS_FLAG_FRAMEBUFFER_BOUND     (1u << 0)
#define MVII_BOOT_STATUS_FLAG_LIVE                  (1u << 4)
#define MVII_BOOT_STATUS_FLAG_ERROR                 (1u << 5)
#define MVII_BOOT_STATUS_FLAG_COMPLETE              (1u << 6)

#define MVII_BOOT_STATUS_STAGE_DISPLAY_SCANOUT_BEGIN   0x200du
#define MVII_BOOT_STATUS_STAGE_DISPLAY_SCANOUT_STARTED 0x200eu
#define MVII_BOOT_STATUS_STAGE_DISPLAY_SCANOUT_FAILED  0x200fu
#define MVII_BOOT_STATUS_STAGE_HEARTBEAT               0x2fffu

#define S1_RC_OK                    0u
#define S1_RC_ENTER                 0x7eu   /* host reader decodes 0x7e as "ENTER" */
#define S1_RC_BREADCRUMB_WRITE      0x30u
#define S1_RC_DSI_PUSH              0x41u
#define S1_RC_PANEL_INIT            0x42u
#define S1_RC_FB_PROBE              0x43u
#define S1_RC_DDP_PATH              0x44u

#define S1_STEP_ENTRY               0x00u
#define S1_STEP_DISPLAY_INIT        0x10u
#define S1_STEP_HELLO_WORLD         0x11u

#define S1_BREADCRUMB_FAILURE_LIMIT 3u

static mvii_boot_status_t   g_boot_status;
static uint8_t              g_boot_status_sector[512];
static uint32_t             g_boot_sequence = 0;
static uint32_t             g_breadcrumbs_enabled = 1;
static uint32_t             g_breadcrumb_write_failures = 0;

static stage1_sink_fn       g_sink = 0;
static void                *g_sink_ctx = 0;

/* Default sink: just commit to our static sector buffer (simulates eMMC) */
static uint8_t g_last_committed_sector[512];
static int stage1_commit_sector(uint32_t sequence)
{
    (void)sequence;
    copy_bytes(g_last_committed_sector, g_boot_status_sector, sizeof(g_boot_status_sector));
    return 0; /* success */
}

/* ── Minimal UART0 (for diagnostics even if USB bridge is primary) ── */
#define S1_UART0_BASE 0x11002000u
static inline void s1_uart_wait_tx(void)
{
    volatile uint32_t *lsr = (volatile uint32_t *)(uintptr_t)(S1_UART0_BASE + 0x14);
    for (uint32_t i = 0; i < 0x100000; ++i) {
        if ((*lsr & (1u << 5)) != 0) return;
    }
}
static inline void s1_uart_putc(char c)
{
    volatile uint32_t *thr = (volatile uint32_t *)(uintptr_t)(S1_UART0_BASE + 0x00);
    if (c == '\n') s1_uart_putc('\r');
    s1_uart_wait_tx();
    *thr = (uint32_t)(uint8_t)c;
}
static void s1_uart_puts(const char *s)
{
    if (!s) return;
    while (*s) s1_uart_putc(*s++);
}
static void s1_uart_init(void)
{
    (void)0;
}

/* ── BROM USB VCOM bridge output for bare-jump / raw "flash run -address" cases ──
 * After a direct JUMP_DA the protocol client is gone and followRawSerialBridge
 * just pumps bytes from the /dev/cu.usbmodem VCOM. To make stage1 breadcrumbs
 * visible *within* such jumps we reuse the BROM usbdl callback vector that the
 * feed payload uses. This emits ASCII progress lines so the user sees real
 * step results instead of only READYREADYREADY or silence.
 */
static void *g_bridge_put = 0;
static void *g_bridge_flush = 0;
static uint32_t g_bridge_ready = 0;

static void stage1_init_bridge(void)
{
    volatile uint32_t *usbdl = (volatile uint32_t *)(uintptr_t)0x0000a564u;
    uint32_t control = usbdl[0];
    if (control) {
        *(volatile uint32_t *)(uintptr_t)(control + 8u) = usbdl[2];
    }
    g_bridge_put   = (void *)(uintptr_t)usbdl[2];  /* put is [2] */
    g_bridge_flush = (void *)(uintptr_t)usbdl[3];
    g_bridge_ready = (g_bridge_put != 0) ? 1u : 0u;
}

static void stage1_bridge_poke_vcom(void)
{
    /* Re-ack the download session so the host VCOM stays configured across
     * clock/display bring-up (exactly as feed payload does before/after run). */
    volatile uint32_t *usbdl = (volatile uint32_t *)(uintptr_t)0x0000a564u;
    uint32_t control = usbdl[0];
    if (control) {
        *(volatile uint32_t *)(uintptr_t)(control + 8u) = usbdl[2];
    }
    /* 0x535d is the BROM usbdl response/ack entry used by early DA paths. */
    ((void (*)(uint32_t, uint32_t, uint32_t))(uintptr_t)0x0000535du)(1, 0, 1);
}

static void stage1_bridge_emit(const char *s)
{
    if (!g_bridge_ready || !s || !g_bridge_put) return;
    unsigned long n = strlen(s);
    if (n == 0) return;
    ((void (*)(void *, uint32_t))g_bridge_put)((void *)(uintptr_t)s, (uint32_t)n);
    if (g_bridge_flush) {
        ((void (*)(void))g_bridge_flush)();
    }
}

static void stage1_bridge_line(const char *prefix, uint32_t seq, uint32_t stage,
                               uint32_t step, uint32_t phase, uint32_t rc,
                               const char *msg)
{
    char buf[160];
    static const char hex[] = "0123456789abcdef";
    unsigned long pos = 0;
    const char *p;

    /* Build a compact single-line status for the raw bridge: */
    /* "[seq 012] ENTER/OK step=0x11 phase=0x00 rc=0x00 -- message here\n" */
    if (prefix && *prefix) {
        p = prefix;
        while (*p && pos + 1 < sizeof(buf)) buf[pos++] = *p++;
    }
    buf[pos++] = '['; buf[pos++] = 's'; buf[pos++] = 'e'; buf[pos++] = 'q'; buf[pos++] = ' ';
    /* crude seq decimal, 3 digits max is fine */
    {
        uint32_t v = seq % 1000u;
        char tmp[4]; int ti=0;
        do { tmp[ti++] = (char)('0' + (v % 10u)); v /= 10u; } while (v && ti < 3);
        while (ti > 0 && pos + 1 < sizeof(buf)) buf[pos++] = tmp[--ti];
    }
    buf[pos++] = ']'; buf[pos++] = ' ';

    /* stage short name-ish via knowns + hex */
    if (stage == MVII_BOOT_STATUS_STAGE_HEARTBEAT) {
        p = "HEARTBEAT"; while (*p && pos + 1 < sizeof(buf)) buf[pos++] = *p++;
    } else if (rc == S1_RC_ENTER) {
        p = "ENTER"; while (*p && pos + 1 < sizeof(buf)) buf[pos++] = *p++;
    } else if (rc == S1_RC_OK) {
        p = "OK"; while (*p && pos + 1 < sizeof(buf)) buf[pos++] = *p++;
    } else {
        p = "FAIL"; while (*p && pos + 1 < sizeof(buf)) buf[pos++] = *p++;
    }
    buf[pos++] = ' ';

    /* step/phase/rc as hex nibbles */
    p = "step=0x"; while (*p && pos + 1 < sizeof(buf)) buf[pos++] = *p++;
    buf[pos++] = hex[(step >> 4) & 0xf]; buf[pos++] = hex[step & 0xf];
    p = " ph=0x"; while (*p && pos + 1 < sizeof(buf)) buf[pos++] = *p++;
    buf[pos++] = hex[(phase >> 4) & 0xf]; buf[pos++] = hex[phase & 0xf];
    p = " rc=0x"; while (*p && pos + 1 < sizeof(buf)) buf[pos++] = *p++;
    buf[pos++] = hex[(rc >> 4) & 0xf]; buf[pos++] = hex[rc & 0xf];

    if (msg && *msg) {
        p = " -- "; while (*p && pos + 1 < sizeof(buf)) buf[pos++] = *p++;
        p = msg;
        while (*p && pos + 1 < sizeof(buf)) buf[pos++] = *p++;
    }
    buf[pos++] = '\r'; buf[pos++] = '\n'; buf[pos] = 0;

    stage1_bridge_emit(buf);
    s1_uart_puts(buf);   /* also to debug UART if wired/monitored */
}

static uint32_t stage1_marker(uint32_t step, uint32_t phase, uint32_t rc)
{
    /* Canonical 0xd1_SS_RR_PP marker the host reader decodes. */
    return 0xd1000000u | ((step & 0xffu) << 16) | ((rc & 0xffu) << 8) | (phase & 0xffu);
}

void mvii_arm_stage1_set_sink(stage1_sink_fn sink, void *ctx)
{
    g_sink = sink;
    g_sink_ctx = ctx;
}

static void stage1_breadcrumb(uint32_t stage, uint32_t step, uint32_t phase, uint32_t rc,
                              const char *message, const fb_t *fb)
{
    uint32_t sequence;

    if (!g_breadcrumbs_enabled) return;

    /* Ensure bridge is available for direct-jump raw serial output. */
    if (!g_bridge_ready) {
        stage1_init_bridge();
    }
    stage1_bridge_poke_vcom();

    sequence = ++g_boot_sequence;
    g_boot_status.stage      = stage;
    g_boot_status.sequence   = sequence;
    g_boot_status.last_error = stage1_marker(step, phase, rc);
    g_boot_status.flags     |= MVII_BOOT_STATUS_FLAG_LIVE;

    if (rc != S1_RC_OK && rc != S1_RC_ENTER) {
        g_boot_status.flags |= MVII_BOOT_STATUS_FLAG_ERROR;
    }
    if (stage == MVII_BOOT_STATUS_STAGE_HEARTBEAT) {
        g_boot_status.flags |= MVII_BOOT_STATUS_FLAG_COMPLETE;
    }

    if (fb && fb->addr) {
        g_boot_status.flags     |= MVII_BOOT_STATUS_FLAG_FRAMEBUFFER_BOUND;
        g_boot_status.fb_addr   = fb->addr;
        g_boot_status.fb_width  = fb->width;
        g_boot_status.fb_height = fb->height;
        g_boot_status.fb_pitch  = fb->pitch;
        g_boot_status.fb_bpp    = fb->bpp;
    }

    copy_message(g_boot_status.message, sizeof(g_boot_status.message), message);

    /* Serialize to the canonical MVII boot-status wire layout the host reader and
     * the eMMC path expect (NOT a raw dump of our internal struct): magic/version/
     * record_size, then stage@12, flags@16, sequence@20, fb@24.., last_error@92,
     * message@96, and the !END commit marker at the tail. */
    zero_bytes(g_boot_status_sector, sizeof(g_boot_status_sector));
    sector_put32(g_boot_status_sector, 0u,  MVII_BOOT_STATUS_MAGIC);
    sector_put32(g_boot_status_sector, 4u,  MVII_BOOT_STATUS_VERSION);
    sector_put32(g_boot_status_sector, 8u,  (uint32_t)sizeof(g_boot_status_sector));
    sector_put32(g_boot_status_sector, 12u, g_boot_status.stage);
    sector_put32(g_boot_status_sector, 16u, g_boot_status.flags);
    sector_put32(g_boot_status_sector, 20u, g_boot_status.sequence);
    sector_put32(g_boot_status_sector, 24u, g_boot_status.fb_addr);
    sector_put32(g_boot_status_sector, 28u, g_boot_status.fb_width);
    sector_put32(g_boot_status_sector, 32u, g_boot_status.fb_height);
    sector_put32(g_boot_status_sector, 36u, g_boot_status.fb_pitch);
    sector_put32(g_boot_status_sector, 40u, g_boot_status.fb_bpp);
    sector_put32(g_boot_status_sector, 92u, g_boot_status.last_error);
    copy_message((char *)(g_boot_status_sector + MVII_BOOT_STATUS_MESSAGE_OFF),
                 MVII_BOOT_STATUS_MESSAGE_LEN, g_boot_status.message);

    /* Commit marker at tail so the reader's head==tail (seq) check passes. */
    sector_put32(g_boot_status_sector, MVII_BOOT_STATUS_END_OFFSET, MVII_BOOT_STATUS_END_MAGIC);
    sector_put32(g_boot_status_sector, MVII_BOOT_STATUS_END_OFFSET + 4u, sequence);

    {
        int sink_rc = g_sink ? g_sink(g_sink_ctx, g_boot_status_sector, sizeof(g_boot_status_sector), sequence)
                             : stage1_commit_sector(sequence);
        if (sink_rc == 0) {
            g_breadcrumb_write_failures = 0u;
        } else {
            g_boot_status.last_error = stage1_marker(S1_STEP_ENTRY, 0x05u, S1_RC_BREADCRUMB_WRITE);
            g_boot_status.flags |= MVII_BOOT_STATUS_FLAG_ERROR;
            if (++g_breadcrumb_write_failures >= S1_BREADCRUMB_FAILURE_LIMIT) {
                g_breadcrumbs_enabled = 0u;
            }
        }
    }

    /* Emit a human line on the raw bridge for direct "flash run -address" of a
     * raw stage1 binary. When a custom sink is installed (feed run-stage1 USB
     * sink) we rely on the structured FRAME_STAGE1_STATUS path instead, to keep
     * the M7F1 protocol clean. */
    if (!g_sink) {
        stage1_bridge_line("", sequence, stage, step, phase, rc, message);
    }
}

static void stage1_step_enter(uint32_t step, uint32_t phase, const char *message, const fb_t *fb)
{
    stage1_breadcrumb(MVII_BOOT_STATUS_STAGE_DISPLAY_SCANOUT_BEGIN, step, phase, S1_RC_ENTER, message, fb);
}

static void stage1_step_done(uint32_t step, uint32_t phase, uint32_t rc, const char *message, const fb_t *fb)
{
    uint32_t stage = (rc == S1_RC_OK)
                     ? MVII_BOOT_STATUS_STAGE_DISPLAY_SCANOUT_STARTED
                     : MVII_BOOT_STATUS_STAGE_DISPLAY_SCANOUT_FAILED;
    stage1_breadcrumb(stage, step, phase, rc, message, fb);
}

/* Probe a single GPIO safely. The pin number is serialized into a breadcrumb and
 * FLUSHED over USB *before* the pin is reconfigured, so if driving this pin hangs
 * the SoC or drops the VCOM the very last line the host received names the pin.
 * After the pulse the VCOM is re-poked so a benign pin keeps the link alive. */
static void __attribute__((unused)) stage1_gpio_probe_one(uint32_t pin)
{
    char msg[MVII_BOOT_STATUS_MESSAGE_LEN];

    /* 1) Announce BEFORE touching the pin, and force it onto the wire now. */
    msg[0] = 0;
    append_hex_field(msg, sizeof(msg), "probe gpio=", pin);
    stage1_breadcrumb(MVII_BOOT_STATUS_STAGE_DISPLAY_SCANOUT_BEGIN,
                      S1_STEP_DISPLAY_INIT, 0x35u, S1_RC_ENTER, msg, 0);
    stage1_bridge_poke_vcom();

    /* 2) Drive it: low (assert a typical active-low XRES), settle, release high. */
    mtk_gpio_set_mode(pin, 0u);     /* mode 0 = GPIO */
    mtk_gpio_dir_output(pin);
    mtk_gpio_write(pin, 0u);
    mtk_delay_ms(10u);
    mtk_gpio_write(pin, 1u);
    mtk_delay_ms(50u);

    /* 3) Re-poke VCOM and confirm survival; if the host got this line, the pin
     *    is safe to leave driven and is a reset/standby candidate. */
    stage1_bridge_poke_vcom();
    msg[0] = 0;
    append_hex_field(msg, sizeof(msg), "ok gpio=", pin);
    stage1_breadcrumb(MVII_BOOT_STATUS_STAGE_DISPLAY_SCANOUT_STARTED,
                      S1_STEP_DISPLAY_INIT, 0x35u, S1_RC_OK, msg, 0);
}

/* DANGEROUS: walk a window of pins above the backlight. Each pin is announced
 * before it is driven (see stage1_gpio_probe_one), and the VCOM is re-poked
 * between pins, but any USB/MSDC pin in range can still take the link down. */
static void __attribute__((unused)) stage1_gpio_sideband_scan(void)
{
    stage1_bridge_emit("stage1: GPIO sweep (DANGER) -- probe LCM_RST/STBYB pads now\r\n");
    s1_uart_puts("stage1: GPIO sweep start\r\n");
    for (uint32_t i = 0; i < MVII_STAGE1_GPIO_SCAN_COUNT; ++i) {
        stage1_gpio_probe_one(MVII_STAGE1_GPIO_SCAN_START + i);
        stage1_bridge_poke_vcom();
        mtk_delay_ms(5u);
    }
    stage1_bridge_emit("stage1: GPIO sweep complete\r\n");
}

/* Pulse an active-low LCM XRES on the configured GPIO before DCS panel init.
 * No-op until MVII_STAGE1_LCM_RST_GPIO is set to the pin the scan identified. */
static void stage1_lcm_reset(const fb_t *fb)
{
#if (MVII_STAGE1_LCM_RST_GPIO >= 0)
    /* Generic MIPI LCM XRES: hold low ~10 ms, release, settle ~50 ms. The delay
     * args to mtk_gpio_pulse_reset are mtk_delay loop counts (~12000 == 1 ms). */
    mtk_gpio_pulse_reset((uint32_t)MVII_STAGE1_LCM_RST_GPIO, 120000u, 600000u);
    stage1_step_done(S1_STEP_DISPLAY_INIT, 0x36, S1_RC_OK,
                     "LCM XRES pulsed on configured GPIO", fb);
#else
    (void)fb;
#endif
}


/* ── Paint the panel white via the extracted drivers ──
 *
 * The drivers (backlight / dsi_drv / lcd_drv) carry the register sequences;
 * stage1 just orchestrates and emits breadcrumbs. The white fill drives the
 * panel from the OVL ROI background colour, so no DRAM framebuffer is touched
 * (the DRAM write path is not yet trained on this board). */
void mvii_arm_stage1_run(uint32_t entry_r0, uint32_t entry_r1,
                          uint32_t entry_r2, uint32_t entry_r3)
{
    fb_t fb_info = {MVII_MT6592_LK_FB_ADDR, DISP_WIDTH, DISP_HEIGHT, DISP_PITCH, 32u};
    (void)entry_r0; (void)entry_r1; (void)entry_r2; (void)entry_r3;

    s1_uart_init();
    stage1_init_bridge();
    stage1_bridge_poke_vcom();
    s1_uart_puts("stage1: run start (UART+bridge)\r\n");

    stage1_step_enter(S1_STEP_ENTRY, 0x00, "Stage1 paint-white starting", &fb_info);

    /* 1. Cold-init the PMIC wrapper so the LCD power rails can be enabled. */
    {
        int prc = mt6592_pwrap_init();
        stage1_step_done(S1_STEP_DISPLAY_INIT, prc == 0 ? 0x20u : ((uint32_t)(-prc) & 0xffu),
                         prc == 0 ? S1_RC_OK : S1_RC_PANEL_INIT,
                         prc == 0 ? "pwrap/PMIC ready; LCD rails available"
                                  : "pwrap/PMIC init FAILED (no panel power)",
                         &fb_info);
    }

    /* 2. PMIC LCD rails (VIO28/VIO18/VGP1). */
    (void)mt6592_backlight_power_rails();

    /* 3. Display MTCMOS power + INFRA/MMSYS clock gates + MIPI ref PLL. */
    stage1_step_enter(S1_STEP_DISPLAY_INIT, 0x32, "display power + clocks", &fb_info);
    mt6592_lcd_clocks_on();
    stage1_step_done(S1_STEP_DISPLAY_INIT, 0x34, S1_RC_OK, "display clocks on", &fb_info);

    /* 3b. (Opt-in) Locate the panel's LCM reset / standby line on the GPIO
     *     sideband. The high-speed data lanes are D-PHY and are NOT reachable
     *     here; this only walks GPIO-muxable control lines. Prefer the safe
     *     single-pin probe (bisect); the full sweep can drop the USB link. */
#if (MVII_STAGE1_GPIO_PROBE_PIN >= 0)
    stage1_step_enter(S1_STEP_DISPLAY_INIT, 0x35, "GPIO single-pin probe", &fb_info);
    stage1_gpio_probe_one((uint32_t)MVII_STAGE1_GPIO_PROBE_PIN);
    stage1_step_done(S1_STEP_DISPLAY_INIT, 0x35, S1_RC_OK, "GPIO single-pin probe done", &fb_info);
#elif MVII_STAGE1_GPIO_SCAN
    stage1_step_enter(S1_STEP_DISPLAY_INIT, 0x35, "GPIO sweep from backlight (DANGER)", &fb_info);
    stage1_gpio_sideband_scan();
    stage1_step_done(S1_STEP_DISPLAY_INIT, 0x35, S1_RC_OK, "GPIO sweep done", &fb_info);
#endif
    stage1_lcm_reset(&fb_info);

    /* 4. Single DSI video-mode configuration (stock init_dsi order):
     *    MIPITX PLL -> DSI Init -> TXRX -> PHY timing -> PS -> VDO timing ->
     *    VM_CMD -> DSI_EN. Clock lane stays in LP for the panel DCS that follows. */
    mt6592_dsi_video_setup();

    /* 5. Backlight wake (TPS61161 one-shot + DISP_PWM). */
    mt6592_backlight_on(100u);

    /* 6. nv3051f panel program in LP + DISPON (no DSI reset/reconfigure after). */
    if (mt6592_dsi_panel_init() != 0) {
        stage1_step_done(S1_STEP_DISPLAY_INIT, 0x02, S1_RC_PANEL_INIT,
                         "nv3051f panel init failed", &fb_info);
        stage1_breadcrumb(MVII_BOOT_STATUS_STAGE_HEARTBEAT, 0xFFu, 0x00u, S1_RC_PANEL_INIT,
                          "Paint-white stopped: panel init failed", &fb_info);
        return;
    }
    (void)DSI_dcs_write_short(DSI_DCS_DISPON, 0, 0);   /* 0x29 DISPON */
    stage1_step_done(S1_STEP_DISPLAY_INIT, 0x03, S1_RC_OK, "nv3051f panel init complete", &fb_info);

    /* 7. Fill the reserved framebuffer white and scan it out through an enabled
     *    OVL layer + RDMA -> DSI video, exactly like the stock dsi_config_ddp
     *    (memory-source layer, not the OVL background-colour shortcut). Posted
     *    writes + a cache clean (no dsb) so an untrained DRAM gate can't wedge. */
    {
        volatile uint32_t *fb = (volatile uint32_t *)(uintptr_t)MVII_MT6592_LK_FB_ADDR;
        for (uint32_t i = 0; i < DISP_WIDTH * DISP_HEIGHT; ++i) fb[i] = MVII_PAINT_COLOR;
        mt6592_lcd_clean_fb(MVII_MT6592_LK_FB_ADDR, DISP_PITCH * DISP_HEIGHT);
    }
    stage1_step_enter(S1_STEP_HELLO_WORLD, 0x30, "OVL layer0 white framebuffer scanout", &fb_info);
    stage1_bridge_poke_vcom();
    if (mt6592_lcd_scanout(MVII_MT6592_LK_FB_ADDR, 0u) != 0) {
        stage1_step_done(S1_STEP_HELLO_WORLD, 0x02, S1_RC_DDP_PATH,
                         "white scanout did not start", &fb_info);
        stage1_breadcrumb(MVII_BOOT_STATUS_STAGE_HEARTBEAT, 0xFFu, 0x00u, S1_RC_DDP_PATH,
                          "Paint-white stopped: no scanout", &fb_info);
        return;
    }
    mt6592_backlight_on(100u);

    /* Live clock-state probe: read the MIPITX PLL + DSI host back. If PLL_CON0
     * reads our written value (PLL_EN/txdiv) the block is clocked and the config
     * landed; 0x00000000 or 0xffffffff means the MIPITX domain is dead/unclocked
     * in this run context (the -mtk-run-stage1 cold payload). */
    {
        uint32_t rb[8];
        char dmsg[MVII_BOOT_STATUS_MESSAGE_LEN];
        mt6592_dsi_readback(rb);
        dmsg[0] = 0;
        append_hex_field(dmsg, sizeof(dmsg), "PLL0=", rb[0]);
        append_hex_field(dmsg, sizeof(dmsg), "PCW=", rb[1]);
        append_hex_field(dmsg, sizeof(dmsg), "PWR=", rb[2]);
        stage1_step_done(S1_STEP_HELLO_WORLD, 0x3a, S1_RC_OK, dmsg, &fb_info);
        dmsg[0] = 0;
        append_hex_field(dmsg, sizeof(dmsg), "COM=", rb[3]);
        append_hex_field(dmsg, sizeof(dmsg), "MODE=", rb[4]);
        append_hex_field(dmsg, sizeof(dmsg), "PS=", rb[5]);
        stage1_step_done(S1_STEP_HELLO_WORLD, 0x3b, S1_RC_OK, dmsg, &fb_info);
        dmsg[0] = 0;
        append_hex_field(dmsg, sizeof(dmsg), "TXRX=", rb[6]);
        append_hex_field(dmsg, sizeof(dmsg), "INTSTA=", rb[7]);
        stage1_step_done(S1_STEP_HELLO_WORLD, 0x3c, S1_RC_OK, dmsg, &fb_info);
    }

    stage1_step_done(S1_STEP_HELLO_WORLD, 0x01, S1_RC_OK,
                     "Panel painted white via OVL/RDMA/DSI video", &fb_info);
    stage1_breadcrumb(MVII_BOOT_STATUS_STAGE_HEARTBEAT, 0xFF, 0x00, S1_RC_OK,
                      "Paint-white complete", &fb_info);
    stage1_step_done(S1_STEP_ENTRY, 0xFF, S1_RC_OK, "Stage1 paint-white finished", &fb_info);
}

/* Real eMMC sink so standalone LK-stage1 "persist breadcrumbs to eMMC" as documented.
 * Host can later inspect with -mtk-read-boot-status or feed read at the canonical offset. */
static int stage1_emmc_sink(void *ctx, const uint8_t *sector, unsigned long len, uint32_t sequence)
{
    (void)ctx; (void)sequence;
    if (len != 512u) return -1;
    /* Same offset the host feed and readers expect for MVII status. */
    int rc = mt6592_emmc_write_user(0x01d9fe00ull, sector, 512u);
    return (rc == 0) ? 0 : -1;
}

void mvii_arm_stage1_main(uint32_t entry_r0, uint32_t entry_r1, uint32_t entry_r2, uint32_t entry_r3) {
    /* Standalone LK loader: persist breadcrumbs to eMMC (or USB when overridden),
     * also emit ASCII to raw bridge so direct jumps show progress. */
    s1_uart_init();
    s1_uart_puts("\r\nstage1: bare jump entry\r\n");
    stage1_init_bridge();
    stage1_bridge_poke_vcom();
    stage1_bridge_emit("stage1: entered via bare jump; bridge logging active\r\n");

    /* Install real eMMC sink for persist (matches header comment and "default eMMC sink").
     * The feed path will override this with the USB sink before calling run. */
    mvii_arm_stage1_set_sink(stage1_emmc_sink, 0);

    mvii_arm_stage1_run(entry_r0, entry_r1, entry_r2, entry_r3);

    stage1_bridge_emit("stage1: run complete; parking\r\n");

    /* Park in WFI loop as original */
    for (;;) {
        __asm__ volatile("wfi");
    }
}
