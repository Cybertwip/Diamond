// SPDX-License-Identifier: GPL-2.0-only
/* Hardware-free fault injection for the complete production panel driver. */
#include <assert.h>
#include <errno.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/types.h>

typedef uint8_t u8;
typedef uint16_t u16;
typedef uint64_t u64;
#define GFP_KERNEL 0
#define EPROBE_DEFER 517
#define GPIOD_ASIS 0
#define ARRAY_SIZE(a) (sizeof(a) / sizeof((a)[0]))
#define container_of(p, t, m) ((t *)((char *)(p) - offsetof(t, m)))
#define IS_ERR(p) ((intptr_t)(p) < 0 && (intptr_t)(p) >= -4095)
#define PTR_ERR(p) ((int)(intptr_t)(p))
#define DRM_MODE_TYPE_DRIVER 1
#define DRM_MODE_TYPE_PREFERRED 2
#define DRM_MODE_CONNECTOR_DSI 1
#define MIPI_DSI_FMT_RGB888 1
#define MIPI_DSI_MODE_VIDEO 1
#define MIPI_DSI_MODE_VIDEO_BURST 2
#define MIPI_DSI_MODE_VIDEO_HSE 4
#define MIPI_DSI_MODE_LPM 8
#define MIPI_DSI_DCS_POWER_MODE_DISPLAY (1 << 2)
#define MIPI_DSI_DCS_POWER_MODE_NORMAL (1 << 3)
#define MIPI_DSI_DCS_POWER_MODE_SLEEP (1 << 4)
#define MIPI_DSI_DCS_POWER_MODE_PARTIAL (1 << 5)
#define MIPI_DSI_DCS_POWER_MODE_IDLE (1 << 6)
#define MODULE_DEVICE_TABLE(a, b)
#define MODULE_DESCRIPTION(s)
#define MODULE_LICENSE(s)
#define module_mipi_dsi_driver(d) \
    static const void *const retained_driver __attribute__((used)) = &(d)

struct device { int unused; };
struct gpio_desc { const char *name; int value; };
struct regulator_bulk_data { const char *supply; };
struct drm_device { int unused; };
struct drm_crtc { u64 count; };
struct drm_connector_state { struct drm_crtc *crtc; };
struct drm_connector { struct drm_device *dev; struct drm_connector_state *state; };
struct backlight_device { int enabled; };
struct drm_display_mode { int type; };
struct drm_panel;
struct drm_panel_funcs {
    int (*prepare)(struct drm_panel *);
    int (*enable)(struct drm_panel *);
    int (*unprepare)(struct drm_panel *);
    int (*get_modes)(struct drm_panel *, struct drm_connector *);
};
struct drm_panel {
    struct device *dev;
    const struct drm_panel_funcs *funcs;
    struct backlight_device *backlight;
    bool prepared, enabled, prepare_prev_first;
};
struct mipi_dsi_device {
    struct device dev;
    unsigned int lanes, format, mode_flags;
    void *private;
};
struct of_device_id { const char *compatible; };
struct mipi_dsi_driver {
    int (*probe)(struct mipi_dsi_device *);
    void (*remove)(struct mipi_dsi_device *);
    void (*shutdown)(struct mipi_dsi_device *);
    struct { const char *name; const struct of_device_id *of_match_table; } driver;
};

struct event { const char *name; int value; };
static struct event events[256];
static unsigned int event_count;
/* Initialize as an already powered bootloader display. ASIS must preserve it. */
static struct gpio_desc gpios[] = {
    { "reset", 0 }, { "power", 1 },
    { "bias-positive", 1 }, { "bias-negative", 1 },
};
static int get_failure = -1, get_count, gpio_calls, gpio_errors[64];
static int enable_calls, disable_calls, regulator_refs;
static int enable_failure, disable_failure;
static int dcs_calls, dcs_failure, error_messages, detach_calls, remove_calls;
static int power_read_result = -EIO, power_read_mode = 0x9c, power_reads;
static int backlight_failure, gpio_read_failure, vblank_limit = 2, vblank_waits;
static struct backlight_device backlight = { 1 };
static void *allocated;

static void event(const char *name, int value)
{
    assert(event_count < ARRAY_SIZE(events));
    events[event_count++] = (struct event){ name, value };
}

static void dev_err(struct device *dev, const char *format, ...)
{
    (void)dev; (void)format; error_messages++;
}

static void dev_info(struct device *dev, const char *format, ...)
{
    (void)dev; (void)format;
}

static int dev_err_probe(struct device *dev, int error, const char *format, ...)
{
    (void)dev; (void)format; error_messages++; return error;
}

static void *devm_kzalloc(struct device *dev, size_t size, int flags)
{
    (void)dev; (void)flags;
    assert(!allocated);
    allocated = calloc(1, size);
    assert(allocated);
    return allocated;
}

static int devm_regulator_bulk_get(struct device *dev, size_t n,
                                  struct regulator_bulk_data *supplies)
{
    (void)dev;
    assert(n == 2);
    assert(!strcmp(supplies[0].supply, "vdd"));
    assert(!strcmp(supplies[1].supply, "vddio"));
    return 0;
}

static struct gpio_desc *devm_gpiod_get(struct device *dev, const char *name,
                                      int flags)
{
    (void)dev;
    assert(flags == GPIOD_ASIS);
    get_count++;
    for (unsigned int i = 0; i < ARRAY_SIZE(gpios); i++) {
        if (strcmp(name, gpios[i].name))
            continue;
        if ((int)i == get_failure)
            return (void *)(intptr_t)-EPROBE_DEFER;
        return &gpios[i];
    }
    assert(!"unknown GPIO request");
    return NULL;
}

static int gpiod_direction_output(struct gpio_desc *gpio, int value)
{
    gpio_calls++;
    assert(gpio_calls < (int)ARRAY_SIZE(gpio_errors));
    event(gpio->name, value);
    if (gpio_errors[gpio_calls])
        return gpio_errors[gpio_calls];
    gpio->value = value;
    return 0;
}

static int gpiod_get_value_cansleep(struct gpio_desc *gpio)
{
    return gpio_read_failure ? -EIO : gpio->value;
}

static int backlight_disable(struct backlight_device *device)
{
    event("backlight-off", 0);
    if (backlight_failure)
        return backlight_failure;
    device->enabled = 0;
    return 0;
}

static u64 drm_crtc_vblank_count(struct drm_crtc *crtc)
{
    return crtc->count;
}

static void drm_crtc_wait_one_vblank(struct drm_crtc *crtc)
{
    vblank_waits++;
    if (vblank_waits <= vblank_limit)
        crtc->count++;
}

static int regulator_bulk_enable(size_t n, struct regulator_bulk_data *supplies)
{
    (void)supplies; assert(n == 2);
    enable_calls++;
    event("regulator-enable", 1);
    if (enable_failure)
        return enable_failure;
    regulator_refs++;
    return 0;
}

static int regulator_bulk_disable(size_t n, struct regulator_bulk_data *supplies)
{
    (void)supplies; assert(n == 2);
    disable_calls++;
    event("regulator-disable", 0);
    assert(regulator_refs == 1);
    if (disable_failure) {
        int ret = disable_failure;
        disable_failure = 0;
        return ret;
    }
    regulator_refs--;
    return 0;
}

static void usleep_range(unsigned long minimum, unsigned long maximum)
{
    assert(maximum >= minimum);
    event("usleep-min", minimum);
}

static void msleep(unsigned int delay)
{
    event("msleep", delay);
}

static ssize_t mipi_dsi_dcs_write_buffer(struct mipi_dsi_device *dsi,
                                        const void *data, size_t length)
{
    (void)dsi;
    assert(length);
    assert(regulator_refs == 1);
    dcs_calls++;
    event("dcs", *(const u8 *)data);
    if (dcs_calls == dcs_failure)
        return -EPIPE;
    return length;
}

static int mipi_dsi_dcs_get_power_mode(struct mipi_dsi_device *dsi, u8 *mode)
{
    (void)dsi;
    assert(regulator_refs == 1);
    power_reads++;
    event("dcs-power-read", power_read_result);
    *mode = power_read_mode;
    return power_read_result;
}

static void mipi_dsi_set_drvdata(struct mipi_dsi_device *dsi, void *data)
{
    dsi->private = data;
}

static void *mipi_dsi_get_drvdata(struct mipi_dsi_device *dsi)
{
    return dsi->private;
}

static int mipi_dsi_attach(struct mipi_dsi_device *dsi)
{
    (void)dsi; return 0;
}

static void mipi_dsi_detach(struct mipi_dsi_device *dsi)
{
    (void)dsi; detach_calls++;
}

static void drm_panel_init(struct drm_panel *panel, struct device *dev,
                           const struct drm_panel_funcs *funcs, int connector)
{
    (void)connector; panel->dev = dev; panel->funcs = funcs;
}

static int drm_panel_of_backlight(struct drm_panel *panel)
{
    panel->backlight = &backlight; return 0;
}

static void drm_panel_add(struct drm_panel *panel)
{
    (void)panel;
}

static void drm_panel_remove(struct drm_panel *panel)
{
    (void)panel; remove_calls++;
}

/* Match the relevant Linux drm_panel.c state behavior, including failures. */
static int drm_panel_prepare(struct drm_panel *panel)
{
    int ret;

    if (panel->prepared)
        return 0;
    ret = panel->funcs->prepare(panel);
    if (ret < 0)
        return ret;
    panel->prepared = true;
    return 0;
}

static int drm_panel_unprepare(struct drm_panel *panel)
{
    int ret;

    if (!panel->prepared)
        return 0;
    ret = panel->funcs->unprepare(panel);
    if (ret < 0)
        return ret;
    panel->prepared = false;
    return 0;
}

static void drm_panel_disable(struct drm_panel *panel)
{
    panel->enabled = false;
}

static int drm_panel_enable(struct drm_panel *panel)
{
    int ret = panel->funcs->enable(panel);
    if (ret < 0)
        return ret;
    /* Match DRM core: illumination follows a successful enable callback. */
    assert(vblank_waits == 2);
    panel->enabled = true;
    backlight.enabled = 1;
    event("backlight-on", 1);
    return 0;
}

static struct drm_display_mode *drm_mode_duplicate(struct drm_device *dev,
                                                   const struct drm_display_mode *mode)
{
    struct drm_display_mode *copy = malloc(sizeof(*copy));
    (void)dev;
    if (copy)
        *copy = *mode;
    return copy;
}

static void drm_mode_set_name(struct drm_display_mode *mode)
{
    (void)mode;
}

static void drm_mode_probed_add(struct drm_connector *connector,
                                struct drm_display_mode *mode)
{
    (void)connector; free(mode);
}

#include "panel-under-test.c"

static void expect_events(unsigned int start, const struct event *expected,
                           size_t count)
{
    if (start + count != event_count) {
        fprintf(stderr, "expected %zu events after %u, got %u total\n",
                count, start, event_count);
        for (unsigned int i = start; i < event_count; i++)
            fprintf(stderr, "  %s=%d\n", events[i].name, events[i].value);
        abort();
    }
    for (size_t i = 0; i < count; i++) {
        if (strcmp(events[start + i].name, expected[i].name) ||
            events[start + i].value != expected[i].value) {
            fprintf(stderr, "event %zu expected %s=%d, got %s=%d\n", i,
                    expected[i].name, expected[i].value,
                    events[start + i].name, events[start + i].value);
            abort();
        }
    }
}

static const struct event power_off_events[] = {
    { "reset", 1 }, { "bias-negative", 0 }, { "bias-positive", 0 },
    { "power", 0 }, { "regulator-disable", 0 },
};

static void expect_shutdown_suffix(void)
{
    assert(event_count >= ARRAY_SIZE(power_off_events));
    expect_events(event_count - ARRAY_SIZE(power_off_events), power_off_events,
                  ARRAY_SIZE(power_off_events));
}

static void expect_power_off_state(struct diamond_hx8279a *ctx)
{
    assert(!regulator_refs && !ctx->prepared && !ctx->supplies_enabled);
    assert(!ctx->power_active);
    assert(gpios[0].value == 1);
    for (unsigned int i = 1; i < ARRAY_SIZE(gpios); i++)
        assert(gpios[i].value == 0);
}

static void expect_bootloader_state(void)
{
    assert(!event_count && !gpio_calls && !enable_calls && !disable_calls);
    assert(gpios[0].value == 0);
    for (unsigned int i = 1; i < ARRAY_SIZE(gpios); i++)
        assert(gpios[i].value == 1);
}

int main(int argc, char **argv)
{
    struct mipi_dsi_device dsi = { 0 };
    struct diamond_hx8279a *ctx;
    int number = argc > 2 ? atoi(argv[2]) : 0;
    int ret;
    unsigned int before;

    assert(argc >= 2);
    if (!strcmp(argv[1], "probe-failure"))
        get_failure = number;
    ret = diamond_hx8279a_probe(&dsi);
    if (get_failure >= 0) {
        assert(ret == -EPROBE_DEFER);
        expect_bootloader_state();
        free(allocated);
        return 0;
    }
    assert(!ret && get_count == 4);
    ctx = mipi_dsi_get_drvdata(&dsi);
    assert(ctx);
    expect_bootloader_state();

    if (!strcmp(argv[1], "probe-only-remove")) {
        diamond_hx8279a_remove(&dsi);
        expect_bootloader_state();
        assert(detach_calls == 1 && remove_calls == 1);
        goto done;
    }
    if (!strcmp(argv[1], "probe-only-shutdown")) {
        diamond_hx8279a_shutdown(&dsi);
        expect_bootloader_state();
        goto done;
    }
    if (!strcmp(argv[1], "regulator-enable-failure")) {
        enable_failure = -EBUSY;
        assert(drm_panel_prepare(&ctx->panel) == -EBUSY);
        assert(event_count == 1 && !strcmp(events[0].name, "regulator-enable"));
        assert(!gpio_calls && !dcs_calls && !disable_calls && !regulator_refs);
        assert(!ctx->power_active && !ctx->supplies_enabled);
        assert(!ctx->panel.prepared && !ctx->prepared);
        goto done;
    }
    if (!strncmp(argv[1], "live-", 5)) {
        struct drm_crtc crtc = { 0 };
        struct drm_connector_state state = { &crtc };
        struct drm_connector connector = { .state = &state };
        /* The earlier MDP takeover guard already hid the stopped stream. */
        backlight.enabled = 0;
        power_read_result = 0;
        assert(!drm_panel_prepare(&ctx->panel));
        assert(ctx->retained_bootloader_panel && ctx->prepared);
        assert(power_reads == 1 && !gpio_calls && !dcs_calls);
        assert(!backlight.enabled && regulator_refs == 1);
        assert(drm_panel_enable(&ctx->panel) == -ENODEV);
        assert(!backlight.enabled && !vblank_waits);
        ctx->connector = &connector;
        if (!strcmp(argv[1], "live-no-vblank")) vblank_limit = 0;
        if (!strcmp(argv[1], "live-one-vblank")) vblank_limit = 1;
        ret = drm_panel_enable(&ctx->panel);
        assert(ret == (vblank_limit == 2 ? 0 : -ETIMEDOUT));
        assert(backlight.enabled == (vblank_limit == 2));
        assert(vblank_waits == (vblank_limit == 0 ? 1 : 2));
        assert(!drm_panel_unprepare(&ctx->panel));
        expect_power_off_state(ctx);
        before = gpio_calls;
        assert(!drm_panel_prepare(&ctx->panel));
        assert(!ctx->retained_bootloader_panel && power_reads == 1);
        assert(gpio_calls == (int)before + 6 && !backlight.enabled);
        assert(!drm_panel_unprepare(&ctx->panel));
        expect_power_off_state(ctx);
        goto done;
    }
    if (!strcmp(argv[1], "inactive-handoff")) {
        power_read_result = 0;
        power_read_mode = number;
        assert(!drm_panel_prepare(&ctx->panel));
        assert(power_reads == 1 && !ctx->retained_bootloader_panel);
        assert(!backlight.enabled && gpio_calls == 6 && dcs_calls == 2);
        assert(!drm_panel_unprepare(&ctx->panel));
        expect_power_off_state(ctx);
        goto done;
    }
    if (!strcmp(argv[1], "handoff-gpio-error")) {
        gpio_read_failure = 1;
        power_read_result = 0;
        assert(!drm_panel_prepare(&ctx->panel));
        assert(!power_reads && !ctx->retained_bootloader_panel);
        assert(!backlight.enabled && gpio_calls == 6);
        assert(!drm_panel_unprepare(&ctx->panel));
        expect_power_off_state(ctx);
        goto done;
    }
    if (!strcmp(argv[1], "backlight-failure")) {
        backlight_failure = -EBUSY;
        assert(drm_panel_prepare(&ctx->panel) == -EBUSY);
        /* Only the reverse cleanup runs; never the reset/on sequence. */
        assert(!dcs_calls && gpio_calls == 4);
        expect_power_off_state(ctx);
        goto done;
    }
    if (!strcmp(argv[1], "prepare-gpio-failure")) {
        assert(number >= 1 && number <= 6);
        gpio_errors[number] = -EIO;
        assert(drm_panel_prepare(&ctx->panel) == -EIO);
        assert(gpio_calls == number + 4 && !dcs_calls);
        expect_shutdown_suffix();
        expect_power_off_state(ctx);
        assert(!ctx->panel.prepared && enable_calls == 1 && disable_calls == 1);
        goto done;
    }
    if (!strcmp(argv[1], "prepare-dcs-failure")) {
        assert(number == 1 || number == 2);
        dcs_failure = number;
        assert(drm_panel_prepare(&ctx->panel) == -EPIPE);
        assert(dcs_calls == number);
        expect_shutdown_suffix();
        expect_power_off_state(ctx);
        assert(!ctx->panel.prepared);
        goto done;
    }
    if (!strcmp(argv[1], "failed-prepare-remove")) {
        gpio_errors[1] = -EIO;
        gpio_errors[2] = -EPERM;
        assert(drm_panel_prepare(&ctx->panel) == -EIO);
        assert(!ctx->panel.prepared && ctx->power_active);
        assert(!regulator_refs && !ctx->supplies_enabled);
        before = event_count;
        diamond_hx8279a_remove(&dsi);
        expect_events(before, power_off_events, ARRAY_SIZE(power_off_events) - 1);
        expect_power_off_state(ctx);
        assert(disable_calls == 1 && detach_calls == 1 && remove_calls == 1);
        goto done;
    }
    if (!strcmp(argv[1], "failed-prepare-shutdown")) {
        dcs_failure = 1;
        disable_failure = -EBUSY;
        assert(drm_panel_prepare(&ctx->panel) == -EPIPE);
        assert(!ctx->panel.prepared && ctx->power_active);
        assert(regulator_refs == 1 && ctx->supplies_enabled);
        before = event_count;
        diamond_hx8279a_shutdown(&dsi);
        expect_events(before, power_off_events, ARRAY_SIZE(power_off_events));
        expect_power_off_state(ctx);
        assert(enable_calls == 1 && disable_calls == 2);
        goto done;
    }

    assert(drm_panel_prepare(&ctx->panel) == 0);
    assert(ctx->prepared && ctx->panel.prepared && ctx->power_active);
    assert(ctx->supplies_enabled && regulator_refs == 1);
    if (!strcmp(argv[1], "cold-enable") || !strcmp(argv[1], "cold-no-vblank") ||
        !strcmp(argv[1], "cold-one-vblank")) {
        struct drm_crtc crtc = { 0 };
        struct drm_connector_state state = { &crtc };
        struct drm_connector connector = { .state = &state };
        assert(diamond_hx8279a_enable(&ctx->panel) == -ENODEV);
        ctx->connector = &connector;
        if (!strcmp(argv[1], "cold-no-vblank")) vblank_limit = 0;
        if (!strcmp(argv[1], "cold-one-vblank")) vblank_limit = 1;
        ret = diamond_hx8279a_enable(&ctx->panel);
        assert(ret == (vblank_limit == 2 ? 0 : -ETIMEDOUT));
        assert(!backlight.enabled); /* Only DRM core enables after success. */
        assert(vblank_waits == (vblank_limit == 0 ? 1 : 2));
        assert(!drm_panel_unprepare(&ctx->panel));
        expect_power_off_state(ctx);
        goto done;
    }
    if (!strcmp(argv[1], "normal")) {
        static const struct event expected[] = {
            { "regulator-enable", 1 }, { "dcs-power-read", -EIO },
            { "backlight-off", 0 }, { "power", 1 }, { "usleep-min", 10000 },
            { "bias-positive", 1 }, { "bias-negative", 1 }, { "usleep-min", 10000 },
            { "reset", 1 }, { "msleep", 20 }, { "reset", 1 }, { "reset", 0 },
            { "msleep", 200 }, { "usleep-min", 50000 },
            { "dcs", 0x11 }, { "msleep", 3 }, { "dcs", 0x29 }, { "msleep", 4 },
        };
        expect_events(0, expected, ARRAY_SIZE(expected));
        before = event_count;
        assert(diamond_hx8279a_prepare(&ctx->panel) == 0);
        assert(event_count == before && enable_calls == 1);
        assert(drm_panel_unprepare(&ctx->panel) == 0);
        expect_shutdown_suffix();
        expect_power_off_state(ctx);
        assert(!ctx->panel.prepared);
        before = event_count;
        assert(diamond_hx8279a_unprepare(&ctx->panel) == 0);
        assert(event_count == before && disable_calls == 1);
        goto done;
    }
    if (!strcmp(argv[1], "unprepare-dcs-failure")) {
        dcs_failure = dcs_calls + 1;
        assert(drm_panel_unprepare(&ctx->panel) == 0);
        expect_shutdown_suffix();
        expect_power_off_state(ctx);
        assert(!ctx->panel.prepared && error_messages);
        goto done;
    }
    if (!strcmp(argv[1], "cleanup-gpio-retry")) {
        assert(number >= 1 && number <= 4);
        gpio_errors[gpio_calls + number] = -EIO;
        assert(drm_panel_unprepare(&ctx->panel) == 0);
        expect_shutdown_suffix();
        assert(!ctx->panel.prepared && !ctx->prepared && ctx->power_active);
        assert(!ctx->supplies_enabled && !regulator_refs && disable_calls == 1);
        before = event_count;
        assert(drm_panel_prepare(&ctx->panel) == 0);
        /* Pending GPIO teardown precedes the second regulator enable. */
        for (unsigned int i = 0; i < ARRAY_SIZE(power_off_events) - 1; i++) {
            assert(!strcmp(events[before + i].name, power_off_events[i].name));
            assert(events[before + i].value == power_off_events[i].value);
        }
        assert(!strcmp(events[before + 4].name, "regulator-enable"));
        assert(enable_calls == 2 && disable_calls == 1 && regulator_refs == 1);
        assert(drm_panel_unprepare(&ctx->panel) == 0);
        expect_power_off_state(ctx);
        assert(disable_calls == 2);
        goto done;
    }
    if (!strcmp(argv[1], "cleanup-regulator-retry")) {
        disable_failure = -EBUSY;
        assert(drm_panel_unprepare(&ctx->panel) == 0);
        assert(!ctx->panel.prepared && !ctx->prepared && ctx->power_active);
        assert(ctx->supplies_enabled && regulator_refs == 1 && disable_calls == 1);
        before = event_count;
        assert(drm_panel_prepare(&ctx->panel) == 0);
        assert(!strcmp(events[before + 4].name, "regulator-disable"));
        assert(!strcmp(events[before + 5].name, "regulator-enable"));
        assert(enable_calls == 2 && disable_calls == 2 && regulator_refs == 1);
        assert(drm_panel_unprepare(&ctx->panel) == 0);
        expect_power_off_state(ctx);
        assert(disable_calls == 3);
        goto done;
    }
    fprintf(stderr, "unknown test case: %s\n", argv[1]);
    abort();
done:
    free(allocated);
    return 0;
}
