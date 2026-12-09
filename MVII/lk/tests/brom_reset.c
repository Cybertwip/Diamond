/* SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later */
/* Host fixture for the production lk_reboot_to_brom() function body.
 * Only MMIO, ARM barriers, delay, charging service and reset are simulated.
 * There is no physical-device access or duplicate reset implementation. */
#include <assert.h>
#include <setjmp.h>
#include <stdint.h>
#include <stdio.h>
#include "j36_boot_intent.h"
#include "j36_brom.h"

enum {
    RESET_CTL = 0x10002058u, USBDL = 0x10002030u, MISC_LOCK = 0x10002050u,
    WDT_MODE = 0x10007000u, WDT_RESTART = 0x10007008u,
    WDT_SWRST = 0x10007014u, WDT_NONRST = 0x10007024u,
    MODE_KEY = 0x22000000u
};
enum fault {
    RESET_SUCCEEDS, RESET_IGNORED, LATCH_RESET_FAILS, LATCH_USBDL_FAILS,
    LATCH_AND_ROLLBACK_FAIL, ROLLBACK_USBDL_FAILS, ROLLBACK_MODE_FAILS,
    ROLLBACK_INTENT_FAILS, TRANSIENT_MODE_ROLLBACK
};

static const uint32_t saved_reset = 0x80u, saved_usbdl = 0x12340000u;
static const uint32_t saved_mode = 0xa0u, saved_intent = 0x12004d25u;
static uint32_t reset_ctl, usbdl, misc_lock, mode, intent;
static unsigned reset_attempts, mode_restores, rollback_attempts;
static unsigned barriers, delays, charger_services, host_vbus_releases;
static unsigned reset_succeeds_at, mode_key_reads, stopped_timer;
static enum fault fault;
static jmp_buf reset_completed;

static uint32_t mtk_read32(uint32_t address)
{
    switch (address) {
    case RESET_CTL: return reset_ctl;
    case USBDL: return usbdl;
    case WDT_MODE: return mode | (mode_key_reads ? MODE_KEY : 0);
    case WDT_NONRST: return intent;
    default: assert(!"unexpected MMIO read"); return 0;
    }
}

static void mtk_write32(uint32_t address, uint32_t value)
{
    switch (address) {
    case MISC_LOCK:
        assert(value == 0 || value == 0xad98u);
        misc_lock = value;
        return;
    case RESET_CTL:
        assert(misc_lock == 0xad98u);
        if (value == saved_reset) {
            ++rollback_attempts;
            if (fault == LATCH_AND_ROLLBACK_FAIL) return;
        } else {
            assert(value == (saved_reset | 1u));
            if (fault == LATCH_RESET_FAILS) return;
        }
        reset_ctl = value;
        return;
    case USBDL:
        assert(misc_lock == 0);
        if (value == 0x444cfffdu &&
            (fault == LATCH_USBDL_FAILS || fault == LATCH_AND_ROLLBACK_FAIL)) return;
        if (value == saved_usbdl && fault == ROLLBACK_USBDL_FAILS) return;
        usbdl = value;
        return;
    case WDT_NONRST:
        if (value == saved_intent && fault == ROLLBACK_INTENT_FAILS) return;
        intent = value;
        return;
    case WDT_MODE:
        assert((value & MODE_KEY) == MODE_KEY);
        if ((value & ~MODE_KEY) == saved_mode) {
            ++mode_restores;
            if (fault == ROLLBACK_MODE_FAILS ||
                (fault == TRANSIENT_MODE_ROLLBACK && mode_restores == 1)) return;
        }
        mode = value & ~MODE_KEY;
        return;
    case WDT_RESTART:
        assert(value == 0x1971u);
        return;
    case WDT_SWRST:
        assert(value == 0x1209u);
        ++reset_attempts;
        assert(reset_ctl == (saved_reset | 1u));
        assert(usbdl == 0x444cfffdu);
        assert(mode == 0x14u);
        assert(intent == j36_clear_restart(saved_intent));
        if (fault == RESET_SUCCEEDS && reset_attempts == reset_succeeds_at)
            longjmp(reset_completed, 1);
        return;
    default:
        assert(!"unexpected MMIO write");
    }
}

static void host_barrier(void) { ++barriers; }
static int delay_ms(uint32_t ms)
{
    assert(ms == 5);
    ++delays;
    return stopped_timer ? -1 : 0;
}
static void lk_park_charger_service(void) { ++charger_services; }
static void release_host_vbus(void) { ++host_vbus_releases; }

/* Extracted unchanged from park_charge.c, except for ARM barrier stubbing. */
#include "brom_reset_function.inc"

static void fixture(enum fault selected)
{
    fault = selected;
    reset_ctl = saved_reset;
    usbdl = saved_usbdl;
    misc_lock = 0;
    mode = saved_mode;
    intent = saved_intent;
    reset_attempts = mode_restores = rollback_attempts = 0;
    barriers = delays = charger_services = host_vbus_releases = 0;
    mode_key_reads = stopped_timer = 0;
    reset_succeeds_at = 1;
}

static void expect_return(int expected, unsigned resets, unsigned rollbacks)
{
    assert(lk_reboot_to_brom() == expected);
    assert(reset_attempts == resets);
    assert(rollback_attempts == rollbacks);
    assert(misc_lock == 0 && host_vbus_releases == 1);
    assert(barriers >= resets + rollbacks + 1);
    if (expected != -3) {
        assert(reset_ctl == saved_reset && usbdl == saved_usbdl);
        assert(mode == saved_mode && intent == saved_intent);
    }
}

static void expect_reset(unsigned attempt)
{
    fixture(RESET_SUCCEEDS);
    reset_succeeds_at = attempt;
    if (setjmp(reset_completed) == 0) {
        (void)lk_reboot_to_brom();
        assert(!"successful simulated reset must not return");
    }
    assert(reset_attempts == attempt && rollback_attempts == 0);
    assert(delays == attempt - 1 && misc_lock == 0);
}

int main(void)
{
    expect_reset(1);
    expect_reset(3);

    fixture(LATCH_RESET_FAILS);
    expect_return(-1, 0, 1);
    assert(mode_restores == 0);
    fixture(LATCH_USBDL_FAILS);
    expect_return(-1, 0, 1);
    fixture(LATCH_AND_ROLLBACK_FAIL);
    expect_return(-3, 0, 3);
    assert(reset_ctl != saved_reset);

    fixture(RESET_IGNORED);
    expect_return(-2, 20, 1);
    assert(charger_services == 2 && delays == 20);
    fixture(RESET_IGNORED);
    mode_key_reads = 1;
    expect_return(-2, 20, 1);
    fixture(RESET_IGNORED);
    stopped_timer = 1;
    expect_return(-2, 20, 1);

    fixture(ROLLBACK_USBDL_FAILS);
    expect_return(-3, 20, 3);
    assert(usbdl != saved_usbdl);
    fixture(ROLLBACK_MODE_FAILS);
    expect_return(-3, 20, 3);
    assert(mode != saved_mode);
    fixture(ROLLBACK_INTENT_FAILS);
    expect_return(-3, 20, 3);
    assert(intent != saved_intent);
    fixture(TRANSIENT_MODE_ROLLBACK);
    expect_return(-2, 20, 2);

    fixture(RESET_IGNORED);
    reset_ctl = ~0u;
    assert(lk_reboot_to_brom() == -1 && reset_attempts == 0 && rollback_attempts == 0 && host_vbus_releases == 0);
    fixture(RESET_IGNORED);
    mode = ~0u;
    assert(lk_reboot_to_brom() == -1 && reset_attempts == 0 && rollback_attempts == 0 && host_vbus_releases == 0);

    puts("14 production BROM reset/rollback scenarios passed (simulated MMIO only)");
    return 0;
}
