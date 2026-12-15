// SPDX-License-Identifier: GPL-2.0-only
#include "panel.h"
#define REG(addr) (*(volatile uint32_t *)(uintptr_t)(addr))
#if BOARD==1
#include "mt6592_board_j36.h"
#include "mt6592_pwrap.h"
#include "mt6592_wifi_platform.h"
int lk_splash_keys_init(void);
unsigned lk_splash_face_button(void);
int lk_power_off_until_wake(void);
void lk_reset_after_power_off(int);
static int keypad;
void hw_init(void) { keypad=lk_splash_keys_init(); }
enum key sample_key(void) {
    uint32_t status;
    if (!mt6592_pwrap_read(0x142,&status) && !(status&2)) return POWER;
    if (!keypad) return NONE;
    unsigned face=lk_splash_face_button();
    if (face) return face;
    static const unsigned pads[]={MT6592_J36_KEY_DPAD_UP_GPIO,MT6592_J36_KEY_DPAD_DOWN_GPIO,
                                  MT6592_J36_KEY_DPAD_LEFT_GPIO,MT6592_J36_KEY_DPAD_RIGHT_GPIO};
    for (unsigned i=0;i<4;i++)
        if (!(REG(0x10005500u+pads[i]/16*16)&(1u<<(pads[i]%16)))) return UP+i;
    return NONE;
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
static uint64_t raw_ticks(void) {
    uint64_t value;
    asm volatile("mrrc p15,1,%Q0,%R0,c14":"=r"(value));
    return value;
}
uint32_t ticks_ms(void) { return raw_ticks()/19200; }
void hw_init(void) {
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
    unsigned state;
    if (read_pon(NULL,0x810,&state)) return NONE;
    if (state&1) return POWER;
    if (state&2) return DOWN;
    if (!(REG(0x01000000u+107*0x1000u+4)&1)) return UP;
    return NONE;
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
