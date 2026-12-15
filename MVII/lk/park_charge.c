// Stock-derived MT6323 ADC and retained fuel-gauge access for the LK park UI.
#include <stdint.h>
#include "mt6592_pwrap.h"
#include "mt6592_disp_hw.h"
#include "../../device/j36-ultra/linux/j36_battery_curve.h"
#include "../../device/j36-ultra/linux/j36_boot_intent.h"
#include "../../device/j36-ultra/linux/j36_brom.h"

#define RTC_BBPU 0x8000u
#define RTC_BBPU_POWER_HOLD 0x000du /* PWREN, PWRBB and AUTO */
#define RTC_PDN1 0x802cu
#define RTC_BYPASS_PWRKEY (1u << 6)
#define RTC_BBPU_CBUSY (1u << 6)
#define RTC_BBPU_POWER_ON 0x430du /* key, PWREN, PWRBB and AUTO */
#define RTC_BBPU_POWER_OFF 0x4309u /* keep PWREN and AUTO set */
#define MT6323_CHRSTATUS 0x0142u
#define MT6323_PWRKEY_RELEASED (1u << 1)

static int read_reg(uint32_t reg, uint32_t *value)
{
    return mt6592_pwrap_read(reg, value);
}

static int update_reg(uint32_t reg, uint32_t clear, uint32_t set)
{
    uint32_t value;
    if (read_reg(reg, &value))
        return -1;
    return mt6592_pwrap_write(reg, (value & ~clear) | set);
}

static uint32_t ticks(void)
{
    return *(volatile uint32_t *)0x10008048u;
}

static int delay_ms(uint32_t ms)
{
    uint32_t start = ticks(), previous = start, stalled = 0;
    for (;;) {
        uint32_t now = ticks();
        if ((uint32_t)(now - start) >= ms * 13000u)
            return 0;
        if (now != previous) {
            previous = now;
            stalled = 0;
        } else if (++stalled >= 1000000u) {
            return -1;
        }
        __asm__ volatile("yield");
    }
}

int lk_take_boot_intent(void)
{
    volatile uint32_t *reg = (volatile uint32_t *)(MTK_WDT_BASE + J36_WDT_NONRST);
    uint32_t value = *reg;
    int intent = j36_restart_pending(value) ? 1 : j36_park_pending(value) ? 2 : 0;
    if (!intent)
        return 0;
    *reg = j36_clear_restart(value);
    __asm__ volatile("dsb sy" ::: "memory");
    return (*reg & J36_RESTART_MASK) == 0 ? intent : 0;
}

/* A reset out of Standard mode can leave GPIO15 driving the OTG boost.
 * Release our own 5 V before using CHRDET to identify external power. */
static void release_host_vbus(void)
{
    const uint32_t pin = 15, bit = 1u << (pin % MTK_GPIO_PIN_PER_REG);
    const uint32_t bank = (pin / MTK_GPIO_PIN_PER_REG) * MTK_GPIO_STRIDE;
    uint32_t mode = mtk_read32(MTK_GPIO_BASE + MTK_GPIO_MODE_BASE +
                               (pin / MTK_GPIO_MODE_PER_REG) * MTK_GPIO_STRIDE);
    if (((mode >> ((pin % MTK_GPIO_MODE_PER_REG) * MTK_GPIO_MODE_BITS)) & MTK_GPIO_MODE_MASK) == 0 &&
        (mtk_read32(MTK_GPIO_BASE + MTK_GPIO_DIR_BASE + bank) & bit) &&
        (mtk_read32(MTK_GPIO_BASE + MTK_GPIO_DOUT_BASE + bank) & bit)) {
        mtk_gpio_write(pin, 0);
        (void)delay_ms(100);
    }
}

/* An absent cable requires multiple successful reads as CHRDET settles. */
int lk_boot_charger_present(void)
{
    uint32_t value;
    unsigned int offline = 0, online = 0;
    release_host_vbus();
    for (unsigned int i = 0; i < 3; ++i) {
        if (i) (void)delay_ms(20);
        if (!read_reg(0x0000, &value)) {
            if (value & (1u << 5)) {
                if (++online == 2) return 1;
            } else if (++offline == 2) return 0;
        }
    }
    return -1;
}

int lk_park_wait_poll(void)
{
    return delay_ms(50);
}

/* Boot-key observation must stop if GPT is unavailable; a stalled clock must
 * never be counted as a completed hold or create an unbounded startup wait. */
int lk_boot_key_wait(unsigned int ms)
{
    return ms <= 100u ? delay_ms(ms) : -1;
}

static int adc(unsigned channel, uint32_t reg)
{
    uint32_t value;
    if (update_reg(0x0758, 0, 1u << 4) ||
        update_reg(0x076e, 1u << channel, 0) ||
        update_reg(0x076e, 0, 1u << channel))
        return -1;
    for (unsigned i = 0; i < 16; ++i) {
        if (delay_ms(1) || read_reg(reg, &value))
            return -1;
        if (value & 0x8000u)
            return (int)(value & 0x7fffu);
    }
    return -1;
}

// The J36's MT6323 watches CHRIN. Sample the charger input, never the
// battery terminals, using Diamond's VCDT divider and the same settled ADC
// conversion as LK. A missing cable and a failed conversion are distinct.
int lk_j36_charger_input_mv(void)
{
    uint32_t status;
    if (read_reg(0x0000, &status) || (status & (1u << 7))) // VCDT_HV_DET
        return -1;
    if (!(status & (1u << 5)))
        return 0;
    int raw = adc(4, 0x0718);
    if (raw < 0 || raw == 0x7fff)
        return -1;
    // 1800 mV * 369 / 39, with a 15-bit result. Cancel 24 before the
    // multiply so the intermediate remains in range on the 32-bit worker.
    return (int)((uint32_t)raw * (225u * 123u) / (13u * 4096u));
}

static int rtc_wait_idle(uint32_t *value)
{
    for (unsigned i = 0; i < 4000; ++i) {
        if (read_reg(RTC_BBPU, value))
            return -1;
        if (!(*value & RTC_BBPU_CBUSY))
            return 0;
    }
    return -1;
}

static int rtc_trigger(void)
{
    uint32_t value;
    if (mt6592_pwrap_write(0x803c, 1))
        return -1;
    return rtc_wait_idle(&value);
}

static int rtc_unlock(void)
{
    return mt6592_pwrap_write(0x8036, 0x586a) || rtc_trigger() ||
           mt6592_pwrap_write(0x8036, 0x9136) || rtc_trigger();
}

// Also used by RAM64 on the running board. Leave the one-shot boot flags
// to LK, and skip the write if the inherited hold is already in place.
int lk_rtc_ensure_power_hold(void)
{
    uint32_t value;
    if (rtc_wait_idle(&value))
        return -1;
    int restored = (value & RTC_BBPU_POWER_HOLD) != RTC_BBPU_POWER_HOLD;
    if (restored && (rtc_unlock() || mt6592_pwrap_write(RTC_BBPU, RTC_BBPU_POWER_ON) ||
        rtc_trigger() || read_reg(RTC_BBPU, &value) ||
        (value & RTC_BBPU_POWER_HOLD) != RTC_BBPU_POWER_HOLD))
        return -1;
    return restored;
}

// Complete the stock preloader handoff before charger or display setup.
int lk_rtc_complete_power_on(void)
{
    uint32_t value;
    int restored = lk_rtc_ensure_power_hold();
    if (restored < 0)
        return -1;
    // Stock LK acknowledges this one-shot key boot after taking the hold.
    if (read_reg(RTC_PDN1, &value))
        return -1;
    if ((value & RTC_BYPASS_PWRKEY) && ((!restored && rtc_unlock()) ||
        mt6592_pwrap_write(RTC_PDN1, value & ~RTC_BYPASS_PWRKEY) || rtc_trigger()))
        return -1;
    return restored;
}

static void save_soc(int percent)
{
    uint32_t value, verify;
    if (read_reg(0x801c, &value) || rtc_unlock())
        return;
    value = (value & ~0xff00u) | ((uint32_t)percent << 8);
    if (mt6592_pwrap_write(0x801c, value) || rtc_trigger())
        return;
    (void)read_reg(0x801c, &verify);
}

// Service the stock preloader's charging configuration without changing
// the negotiated current, CV, autonomous charging or protection settings.
// RAM64 separates missing CHRDET (0), serviced (1), watchdog disabled (2)
// and transaction failure (-1). Only transaction failures need a retry.
int lk_park_charger_checked(void)
{
    uint32_t charger, watchdog;
    if (read_reg(0x0000, &charger))
        return -1;
    if (!(charger & (1u << 5)))
        return 0;
    if (read_reg(0x001a, &watchdog))
        return -1;
    if (!(watchdog & (1u << 4))) {
#ifdef RAM64_POWER_STATS
        return 2;
#else
        return 0;
#endif
    }
    int status = update_reg(0x001e, 1u, 1u << 1);
    if (mt6592_pwrap_write(0x001a, watchdog | (1u << 8)) || status)
        return -1;
    return 1;
}

void lk_park_charger_service(void)
{
    (void)lk_park_charger_checked();
}

int lk_power_off_until_wake(void)
{
    static const unsigned int pads[] = { 90, 110, 112 };
    uint32_t status;
    int released = 0, staged = 0, sent = 0;
    unsigned int charger_polls = 0;

    release_host_vbus();
    for (unsigned int i = 0; i < sizeof pads / sizeof pads[0]; ++i) {
        mtk_gpio_write(pads[i], 0);
        mtk_gpio_dir_output(pads[i]);
        mtk_gpio_set_mode(pads[i], 0);
    }
    for (unsigned int poll = 0;; ++poll) {
        if (!read_reg(MT6323_CHRSTATUS, &status)) {
            if (status & MT6323_PWRKEY_RELEASED) {
                released = 1;
                if (!staged && !rtc_unlock() && !read_reg(MT6323_CHRSTATUS, &status)) {
                    if (!(status & MT6323_PWRKEY_RELEASED))
                        return 1;
                    staged = !mt6592_pwrap_write(RTC_BBPU, RTC_BBPU_POWER_OFF);
                }
                if (staged && !sent && !mt6592_pwrap_write(0x803c, 1)) {
                    sent = 1;
                    (void)rtc_wait_idle(&status);
                }
            } else if (released) {
                return 1;
            }
        }
        if (poll % 50 == 0)
            lk_park_charger_service();
        /* VBUS can hold the rail up after BBPU accepts the cut. Restart
         * through LK's normal wake decision just as Linux does after off. */
        if (sent && !read_reg(0x0000, &status) && (status & (1u << 5))) {
            if (++charger_polls >= 5)
                return 2;
        } else {
            charger_polls = 0;
        }
        // A stopped preloader GPT still returns control to the key sampler.
        (void)delay_ms(20);
    }
}

// The preloader's software-boot flag gets past a released wake key.
// A wake after power-off carries no Dashboard restart intent.
void lk_reset_after_power_off(int wake)
{
    volatile uint32_t *const wdt = (volatile uint32_t *)0x10007000u;
    wdt[0x08 / 4] = 0x1971;
    wdt[0] = (wdt[0] & ~0x49u) | 0x22000004u;
    uint32_t old = wdt[J36_WDT_NONRST / 4];
    wdt[J36_WDT_NONRST / 4] = (wake == 1 ? j36_mark_restart(old) : j36_mark_charge_park(old)) | (1u << 1);
    __asm__ volatile("dsb sy" ::: "memory");
    (void)delay_ms(100);
    for (;;) {
        wdt[0x14 / 4] = 0x1209;
        __asm__ volatile("dsb sy" ::: "memory");
        (void)delay_ms(5);
    }
}

/* The normal ROM-download/watchdog request already used by this board's
 * loader. Bounded retries preserve a usable boot if the reset is ignored.
 * -1: request rejected, original state restored; -2: reset did not complete,
 * original state restored; -3: rollback unverified, stop normal boot. */
int lk_reboot_to_brom(void)
{
    const uint32_t misc_lock = J36_BOOT_MISC_BASE + J36_MISC_LOCK;
    const uint32_t reset_ctl = J36_BOOT_MISC_BASE + J36_RESET_CTL;
    const uint32_t usbdl = J36_BOOT_MISC_BASE + J36_USBDL, wdt = 0x10007000u;
    const uint32_t mode_key = 0x22000000u;
    uint32_t previous_reset = mtk_read32(reset_ctl);
    uint32_t previous_usbdl = mtk_read32(usbdl);
    uint32_t previous_mode = mtk_read32(wdt);
    uint32_t previous_intent = mtk_read32(wdt + J36_WDT_NONRST);
    int reset_armed = 0, failure = -1;

    if (previous_reset == ~0u || previous_usbdl == ~0u ||
        previous_mode == ~0u || previous_intent == ~0u)
        return -1;
    release_host_vbus();
    mtk_write32(misc_lock, J36_MISC_LOCK_KEY);
    mtk_write32(reset_ctl, previous_reset | 1u);
    mtk_write32(misc_lock, 0u);
    mtk_write32(usbdl, J36_BROM_REQUEST);
    __asm__ volatile("dsb sy" ::: "memory");
    if (!j36_brom_latched(mtk_read32(usbdl), mtk_read32(reset_ctl)))
        goto restore;

    /* Do not carry an older Dashboard/charging intent through this request. */
    reset_armed = 1;
    failure = -2;
    mtk_write32(wdt + J36_WDT_NONRST, j36_clear_restart(previous_intent));
    __asm__ volatile("dsb sy" ::: "memory");
    mtk_write32(wdt + 0x08u, 0x1971u);
    mtk_write32(wdt, 0x22000014u);
    for (unsigned attempt = 0; attempt < 20; ++attempt) {
        mtk_write32(wdt + 0x14u, 0x1209u);
        __asm__ volatile("dsb sy" ::: "memory");
        (void)delay_ms(5);
        if ((attempt + 1u) % 10u == 0)
            lk_park_charger_service();
    }

restore:
    for (unsigned attempt = 0; attempt < 3; ++attempt) {
        mtk_write32(misc_lock, J36_MISC_LOCK_KEY);
        mtk_write32(reset_ctl, previous_reset);
        mtk_write32(misc_lock, 0u);
        mtk_write32(usbdl, previous_usbdl);
        if (reset_armed) {
            mtk_write32(wdt + J36_WDT_NONRST, previous_intent);
            mtk_write32(wdt + 0x08u, 0x1971u);
            mtk_write32(wdt, previous_mode | mode_key);
        }
        __asm__ volatile("dsb sy" ::: "memory");
        if (mtk_read32(reset_ctl) == previous_reset &&
            mtk_read32(usbdl) == previous_usbdl &&
            mtk_read32(wdt + J36_WDT_NONRST) == previous_intent &&
            (mtk_read32(wdt) | mode_key) == (previous_mode | mode_key))
            return failure;
        (void)delay_ms(5);
    }
    return -3;
}

static int median(int samples[5])
{
    for (unsigned i = 1; i < 5; ++i)
        for (unsigned j = i; j > 0 && samples[j] < samples[j-1]; --j) {
            int t = samples[j]; samples[j] = samples[j-1]; samples[j-1] = t;
        }
    return samples[2];
}

int lk_park_retained_soc(void)
{
    uint32_t value;
    if (!read_reg(0x801c, &value) && (value >> 8) > 0 &&
        (value >> 8) <= 100)
        return (int)(value >> 8);
    return -1;
}

// Seed from the same retained SOC or wake OCV as Linux, then integrate
// actual ISENSE/BATSNS current. Never treat the charger input as the cell.
int lk_park_sample(int online)
{
    static int soc = -1;
    static uint32_t last;
    static uint32_t accumulated;
    static int previous_online = -1;
    int bat[5], delta[5];
    uint32_t now = ticks(), elapsed = (now - last) / 13000u;
    last = now;
    if (online != previous_online) {
        elapsed = 0;
        accumulated = 0;
        previous_online = online;
    }
    // Retained SOC is independent of both the cable and ADC availability.
    // Load it before sampling so a transient conversion failure during an
    // input transition cannot erase an established gauge.
    if (soc < 0)
        soc = lk_park_retained_soc();
    for (unsigned i = 0; i < 5; ++i) {
        bat[i] = adc(7, 0x0714);
        int sense = adc(6, 0x0716);
        if (bat[i] < 0 || sense < 0) {
            accumulated = 0;
            return soc;
        }
        delta[i] = sense - bat[i];
    }
    int mv = median(bat) * 7200 / 32768;
    if (mv < 2500 || mv > 4500) {
        accumulated = 0;
        return soc;
    }
    if (soc < 0) {
        uint32_t value;
        if (online == 1) {
            if (read_reg(0x0724, &value))
                return -1;
            int ocv = (int)(value & 0x7fffu) * 7200 / 32768 + 8;
            if (ocv < 2500 || ocv > 4500)
                return -1;
            soc = j36_battery_percent_from_ocv(ocv);
        } else if (online == 0) {
            soc = j36_battery_percent_from_ocv(mv);
        } else {
            return -1;
        }
    }
    int difference = median(delta);
    // Reject implausible current samples and intervals across missed polls.
    if (soc < 99 && online == 1 && difference > 0 && difference <= 1000 && elapsed <= 2000) {
        int ma = difference * 112500 / 34816;
        accumulated += (uint32_t)ma * elapsed;
        // 3000 mAh pack: 108,000,000 mA-ms per percentage point.
        if (accumulated >= 108000000u && soc < 99) {
            accumulated -= 108000000u;
            ++soc;
            save_soc(soc);
        }
    }
    return soc;
}
