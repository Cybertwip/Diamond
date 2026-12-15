// SPDX-License-Identifier: GPL-2.0-only
#include "panel.h"
#include "buttons.h"
#define REG(addr) (*(volatile uint32_t *)(uintptr_t)(addr))
#if BOARD==1
#include "mt6592_board_j36.h"
#include "mt6592_pwrap.h"
#include "mt6592_wifi_platform.h"
int lk_splash_keys_init(void);
void lk_splash_axis_init(void);
int lk_splash_axis(void);
int lk_power_off_until_wake(void);
void lk_reset_after_power_off(int);
static const unsigned pads[]={MT6592_J36_KEY_DPAD_UP_GPIO,MT6592_J36_KEY_DPAD_DOWN_GPIO,
                              MT6592_J36_KEY_DPAD_LEFT_GPIO,MT6592_J36_KEY_DPAD_RIGHT_GPIO};
static struct j36_buttons buttons;
static unsigned keypad, inputs;
void hw_init(void) {
    keypad=lk_splash_keys_init();
    // Same input pull-ups as Diamond. Leave the pad mux alone, never
    // drive the switches, and support Vol +/- alongside the D-pad.
    for (unsigned i=0;i<4;i++) {
        unsigned pin=pads[i], bit=1u<<(pin%16);
        if ((REG(0x10005600u+pin/5*16)>>((pin%5)*3))&7) continue;
        unsigned bank=0x10005000u+pin/16*16;
        REG(bank+8)=bit;
        REG(bank+0x204)=bit;
        REG(bank+0x104)=bit;
        inputs|=1u<<i;
    }
}
enum key sample_key(void) {
    uint32_t status, matrix=0, pad=0;
    int power=mt6592_pwrap_read(0x142,&status) ? -1 : !(status&2);
    if (keypad) {
        const volatile uint16_t *kpd=(void *)0x10011000u;
        matrix=~(kpd[2] | ((uint32_t)kpd[4]<<16));
    }
    for (unsigned i=0;i<4;i++)
        if (!(REG(0x10005500u+pads[i]/16*16)&(1u<<(pads[i]%16)))) pad|=1u<<i;
    enum key key=j36_sample(&buttons,matrix,pad&inputs,power);
    if (key || !navigation_active()) return key;
    // Use Diamond's two vertical stick channels only while a menu is
    // open. Require a neutral sample before accepting stick input.
    static int started,neutral;
    if (!started) { lk_splash_axis_init(); started=1; }
    int axis=lk_splash_axis();
    if (axis>-600 && axis<600) neutral=1;
    if (!neutral) return NONE;
    return axis < -2000 ? UP : axis > 2000 ? DOWN : NONE;
}
void power_request(int reboot) {
    lk_reset_after_power_off(reboot ? 1 : lk_power_off_until_wake());
}
uint64_t mt6592_timer_microseconds(void) {
    static uint32_t previous;
    static uint64_t elapsed;
    uint32_t tick=REG(0x10008048u);
    elapsed+=tick-previous;
    previous=tick;
    return elapsed/13u;
}
uint32_t ticks_ms(void) { return mt6592_timer_microseconds()/1000u; }
void minos_machine64_io_yield(void) { host->service(host->worker); }
void mt6592_pmic_charger_service(void) { minos_machine64_io_yield(); }
void mvii_console_watchdog_kick(void) { minos_machine64_io_yield(); }
void mt6592_uart_puts(const char *s) { (void)s; }
void mt6592_uart_put_hex32(uint32_t v) { (void)v; }
void mt6592_uart_put_dec(uint64_t v) { (void)v; }
void mt6592_uart_putc(char v) { (void)v; }
void mt6592_bootstatus_log_text(const char *s) { (void)s; }
#else
#define DIAMOND_PON_HOST_TEST
#include "pm8916-poweroff-sequence.h"
static uintptr_t obs;
#define VOL_UP (0x01000000u+107*0x1000u)
static uint64_t raw_ticks(void) {
    uint64_t value;
    asm volatile("mrrc p15,1,%Q0,%R0,c14":"=r"(value));
    return value;
}
uint32_t ticks_ms(void) { return raw_ticks()/19200; }
void hw_init(void) {
    // volume_up_default in msm8916-alcatel-pixi7.dts. Only change the
    // pull on an input already configured as GPIO by aboot.
    unsigned pin=REG(VOL_UP);
    if (!(pin&0x23cu)) REG(VOL_UP)=pin|3u;
    uint32_t version=REG(0x0200f000);
    if (version<0x20010000 || version>=0x50000000) return;
    for (unsigned i=0;i<128;i++) {
        if (((REG(0x0200f800+4*i)>>8)&0xfff)==8) {
            obs=0x02c00000+0x8000*i;
            break;
        }
    }
}
static int transfer(uintptr_t channel, unsigned cmd) {
    REG(channel)=cmd;
    asm volatile("dsb sy" ::: "memory");
    for (unsigned i=0;i<4096;i++) {
        unsigned s=REG(channel+8);
        if (s&14) return -EIO;
        if (s&1) return 0;
    }
    return -ETIMEDOUT;
}
static int read_pon(void *ctx,unsigned reg,unsigned *value) {
    (void)ctx;
    if (!obs || reg>>8!=8 || transfer(obs,(1u<<27)|((reg&255)<<4))) return -EIO;
    *value=REG(obs+0x18)&255;
    return 0;
}
enum key sample_key(void) {
    unsigned state=0;
    int valid=!read_pon(NULL,0x810,&state);
    return pixi_sample(valid,state,!(REG(VOL_UP+4)&1));
}
static int update_pon(void *ctx,unsigned reg,unsigned mask,unsigned value) {
    unsigned old;
    if ((reg!=0x85a && reg!=0x85b) || read_pon(ctx,reg,&old)) return -EIO;
    uintptr_t channel=obs-0x800000;
    REG(channel+0x10)=(old&~mask)|(value&mask);
    asm volatile("dsb sy" ::: "memory");
    return transfer(channel,(reg&255)<<4);
}
static void settle(void *ctx) {
    (void)ctx;
    uint64_t start=raw_ticks();
    while (raw_ticks()-start<9600) asm volatile("yield");
}
void power_request(int reboot) {
    const struct diamond_pon_io io={NULL,read_pon,update_pon,settle};
    unsigned revision,old,enable;
    if (read_pon(NULL,0x801,&revision) || read_pon(NULL,0x85a,&old)) return;
    unsigned reg=revision ? 0x85b : 0x85a;
    if (read_pon(NULL,reg,&enable)) return;
    int rc=diamond_pon_prepare_reset(&io,reboot ? 7 : DIAMOND_PON_SHUTDOWN);
    if (!rc) {
        asm volatile("dsb sy" ::: "memory");
        REG(0x004ab000)=0;
        asm volatile("dsb sy" ::: "memory");
        for (unsigned i=0;i<2000;i++) settle(NULL);
    }
    // The PMIC rejected the transition, or PS_HOLD did not take effect.
    update_pon(NULL,reg,128,0);
    settle(NULL);
    update_pon(NULL,0x85a,15,old);
    update_pon(NULL,reg,128,enable);
}
#endif
