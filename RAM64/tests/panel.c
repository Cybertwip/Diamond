#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#define PANEL_TEST
#define STORAGE_TEST
#include "storage.c"
#include "ui.c"
#include "buttons.h"

#if BOARD==1
#define J36_REQUIRE_STICK_CENTER 1
static uint32_t *light_reg(uint32_t address);
#define REG(addr) (*light_reg(addr))
#include "j36_idle.h"
#undef REG
static uint32_t light_mode, display_power, display_gates, pwm_enabled, pwm;
static uint32_t *light_reg(uint32_t address) {
    switch (address) {
        case 0x10005720: return &light_mode;
        case 0x1000660c: case 0x10006610: return &display_power;
        case 0x14000100: case 0x14000110: return &display_gates;
        case 0x1400a000: assert(!display_gates); return &pwm_enabled;
        case 0x1400a0ac: assert(pwm_enabled); return &pwm;
        default: abort();
    }
}
static void test_idle_light(void) {
    uint32_t t=UINT32_MAX-1000u;
    struct j36_light light={.last=t};
    light_mode=1;
    display_power=8;
    pwm_enabled=1u<<16;
    pwm=1023u|(122u<<16);
    j36_idle_light(&light,t+29999u,0);
    assert(pwm>>16==122);
    j36_idle_light(&light,t+30000u,0);
    assert(pwm==(1023u|(61u<<16)));
    j36_idle_light(&light,t+30001u,1);
    assert(pwm==(1023u|(122u<<16)));
    display_gates=1;
    j36_idle_light(&light,t+60001u,0);
    assert(!light.dim);
    display_gates=0;
    pwm=1023u|(61u<<16);
    j36_idle_light(&light,t+90001u,0);
    j36_idle_light(&light,t+90002u,1);
    assert(!light.dim && pwm>>16==61);
}
static unsigned adc[20];
static unsigned splash_adc_read(unsigned reg) { return adc[reg]; }
static void splash_adc_write(unsigned reg,unsigned value) { adc[reg]=value; }
#include "../../device/j36-ultra/linux/j36_splash_axes.h"
static void test_stick_arming(void) {
    splash_axes_start(0);
    assert(splash_axis_sample(1000,325)==0);
    for (unsigned i=0;i<8;i++) {
        // A centered left stick must not enable an unconnected right stick.
        adc[19]=i%2 ? 0 : 4096u|(i==0 ? 0 : i==2 ? 2350 : i==4 ? 3900 : 800);
        adc[18]=i%2 ? 4096u : 0;
        int axis=splash_axis_sample(2000+i*1000,325);
        assert(i<4 ? axis==0 : i<6 ? axis < -2000 : axis > 2000);
    }
}
#endif

uint8_t tag[16];
static uint8_t disk[1024*1024];
static unsigned record_lba, writes, elapsed, actions;
static enum key held;
#if BOARD==1
// Model GPIO 93 on the affected J36. It stays low with just the pull-up.
// SET/CLR address aliases must leave the other bits in the bank alone.
static unsigned gpio[0x800/4], pulses, sampled;
enum { UP_BIT=1u<<13, UP_MUX=0x720/4, UP_IN=0x550/4 };
static unsigned dpad_read(unsigned reg) {
    if (gpio[0x50/4]&UP_BIT) {
        assert(reg==0x550 && !sampled);
        sampled=1;
        return held==UP ? 0 : UP_BIT;
    }
    return gpio[reg/4];
}
static void dpad_write(unsigned reg,unsigned value) {
    if (gpio[0x50/4]&UP_BIT) {
        assert(sampled && reg==0x58 && value==UP_BIT);
        sampled=0;
    }
    if (reg>=0x600) {
        assert(reg==0x720 && value==(gpio[UP_MUX]&~(7u<<9)));
        gpio[UP_MUX]=value;
        return;
    }
    if (reg<0x100 && (reg&15)==4) {
        assert(reg==0x54 && value==UP_BIT);
        assert(!(gpio[UP_MUX]&(7u<<9)) && !(gpio[0x150/4]&UP_BIT));
        assert(gpio[0x450/4]&UP_BIT);
        pulses++;
    }
    unsigned *r=&gpio[(reg&~15u)/4];
    if ((reg&15)==4) *r|=value;
    else { assert((reg&15)==8); *r&=~value; }
}
#include "j36_dpad.h"
static struct j36_dpad dpad;
static struct j36_buttons buttons;
static void test_dpad(void) {
    struct j36_dpad test;
    gpio[0x520/4]=gpio[0x510/4]=gpio[0x500/4]=0xffff;
    gpio[UP_MUX]=2u<<9; // unknown mux must be left alone
    dpad_init(&test);
    assert(test.inputs==14 && !dpad_sample(&test,1));
    gpio[UP_MUX]=0;
    gpio[UP_IN]=UP_BIT; // boards with working pull-ups stay passive
    dpad_init(&test);
    assert(!dpad_sample(&test,1));
    gpio[UP_IN]=0;
    assert(dpad_sample(&test,1)==1 && !pulses);
    gpio[UP_MUX]=(1u<<9)|7;
    dpad_init(&test);
    assert(gpio[UP_MUX]==7 && test.inputs==15);
    held=UP;
    assert(!dpad_sample(&test,0) && !pulses);
    assert(!dpad_sample(&test,1) && pulses==1); // held across boot
    held=NONE;
    assert(!dpad_sample(&test,1) && pulses==2);
    held=UP;
    assert(dpad_sample(&test,1)==1 && pulses==3);
    assert(!(gpio[0x50/4]&UP_BIT) && (gpio[0x150/4]&gpio[0x250/4]&UP_BIT));
    held=NONE;
}
#endif
static _Alignas(4) uint8_t pixels[W*H*4+4];
static struct controls io={.fb=pixels};
int sector(unsigned lba,void *data,int write) {
    unsigned pos=(lba-BOOT_SECTOR)*512;
    assert(lba>=BOOT_SECTOR && pos+512<=sizeof disk);
    if (write) {
        assert(lba==record_lba || lba==record_lba+1);
        memcpy(disk+pos,data,512);
        writes++;
    } else memcpy(data,disk+pos,512);
    return 0;
}
void hw_init(void) {
#if BOARD==1
    dpad_init(&dpad);
#endif
}
void power_request(int rebooting) { actions+=rebooting ? 1 : 10; }
uint32_t ticks_ms(void) { return elapsed; }
enum key sample_key(void) {
#if BOARD==1
    gpio[0x520/4]=held==DOWN ? 0 : 0xffff;
    gpio[0x510/4]=held==LEFT ? 0 : 0xffff;
    gpio[0x500/4]=held==RIGHT ? 0 : 0xffff;
    unsigned pad=dpad_sample(&dpad,navigation_active());
    assert(!(gpio[0x50/4]&UP_BIT) && !sampled);
    if (!held || (held>=UP && held<=RIGHT)) return j36_sample(&buttons,0,pad,0);
#endif
    return held;
}
#if BOARD==1
mt6592_wifi_scan_result networks[20];
unsigned network_count;
static unsigned auto_scans;
enum status wifi;
enum wifi_problem wifi_problem;
void wifi_scan(int automatic) {
    if (automatic) {
        auto_scans++;
        wifi=JOINING;
        network_count=0;
        return;
    }
    strcpy(networks[0].ssid,"Test");
    networks[0].encrypted=1;
    network_count=1;
    wifi=SCANNED;
}
void wifi_connect(unsigned index,const char *value) { assert(!index && !strcmp(value,"qqqqqqqq")); }
void wifi_off(void) { wifi=OFFLINE; network_count=0; }
void wifi_poll(void) {}
static unsigned dhcp, attempt, session;
int network_ready(void) { return dhcp; }
int network_joined(void) { return session; }
unsigned network_dhcp_attempt(void) { return attempt; }
int network_dhcp_delayed(void) { return attempt>1; }
#else
struct wcnss_status wcnss_probe(const volatile uint32_t *smem) {
    assert((uintptr_t)smem==0x86300000u);
    return (struct wcnss_status){0};
}
enum nv_status pixi_nv_probe(void) { return NV_IO; }
enum wcnss_step wcnss_begin(volatile uint32_t *smem,volatile uint32_t *mailbox,
                            enum nv_status status,uint32_t now) {
    assert(smem==PIXI_SMEM && (uintptr_t)mailbox==0x0b011008u && status==NV_IO && now==now_ms);
    return WC_IDLE;
}
enum wcnss_step wcnss_poll(uint32_t now) { assert(now==now_ms); return WC_IDLE; }
#endif
static unsigned hold(enum key key) {
    held=key;
    unsigned flags=0;
    for (unsigned i=0;i<6;i++) { elapsed+=15; flags|=panel(&io,0); }
    return flags;
}
static unsigned tap(enum key key) { unsigned flags=hold(key); return flags|hold(NONE); }
static void test_glyph(const char *s,unsigned code,unsigned scale) {
    const unsigned bpp=BOARD==1 ? 4 : 3;
    const struct glyph *g=lookup(code);
    assert(g->code==code);
    rect(0,0,33,32,0);
    text(0,0,s,0x123456,32);
    for (unsigned y=0;y<32;y++) {
        for (unsigned x=0;x<=32;x++) {
            unsigned pos=(((H-480)/2+y)*W+x)*bpp;
            int ink=x<16*scale && (g->rows[y/2]&(0x8000u>>(x/scale)));
            assert(pixels[pos]==(ink ? 0x56 : 0));
            assert(pixels[pos+1]==(ink ? 0x34 : 0));
            assert(pixels[pos+2]==(ink ? 0x12 : 0));
        }
    }
#if BOARD==2
    rect(0,0,17,16,0);
    draw_text(0,0,s,0x123456,16,1);
    for (unsigned y=0;y<16;y++) {
        for (unsigned x=0;x<=16;x++) {
            unsigned mask=scale==1 ? 0xc000u : 0x8000u;
            int ink=x<8*scale && (g->rows[y]&(mask>>(2*x/scale)));
            unsigned pos=(((H-480)/2+y)*W+x)*bpp;
            assert(pixels[pos]==(ink ? 0x56 : 0));
        }
    }
#endif
}
#if BOARD==1
static unsigned after(unsigned delta) { elapsed+=delta; return panel(&io,0); }
static void restart(unsigned configured) {
    held=NONE;
    wifi_off();
    view=CLOSED;
    notice_until=toast=restore=0;
    memset(&prefs,0,sizeof prefs);
    io.configured=configured;
    panel(&io,1);
    assert(!strcmp(prefs.wifi.ssid,"Test"));
}
static void test_interfaces(void) {
    strcpy(prefs.wifi.ssid,"Test");
    prefs.transport=LINK_AUTO;
    assert(!settings_save());
    elapsed=UINT32_MAX-1200;
    restart(0);
    unsigned before=writes;
    assert(!(after(2999)&PREFER_WIFI));
    assert((after(1)&PREFER_WIFI) && auto_scans==1 && wifi==JOINING);
    io.configured=1;
    assert(!(after(1)&PREFER_WIFI) && wifi==OFFLINE);
    restart(1); // cold boot with the USB host already configured
    for (unsigned i=0;i<60;i++)
        assert(!(after(3000)&PREFER_WIFI) && auto_scans==1 && wifi==OFFLINE);
    // A reset must not start radio calibration during USB enumeration.
    io.configured=0;
    assert(!(after(2999)&PREFER_WIFI) && auto_scans==1);
    io.configured=1;
    assert(!(after(1)&PREFER_WIFI) && auto_scans==1);
    io.configured=0;
    assert((after(3000)&PREFER_WIFI) && auto_scans==2 && wifi==JOINING);
    wifi=ONLINE; dhcp=session=1;
    assert(after(1)&PREFER_WIFI);
    io.configured=1;
    assert(!(after(1)&PREFER_WIFI) && wifi==OFFLINE);
    radio_request=USER_JOIN; wifi=ONLINE;
    assert((after(1)&PREFER_WIFI) && wifi==ONLINE && manual_wifi);
    session=0;
    assert(!(after(1)&PREFER_WIFI) && wifi==ONLINE && writes==before);
    dhcp=0;
    go(INTERFACE,LINK_USB); press(ACCEPT);
    restart(0);
    assert(prefs.transport==LINK_USB && !(after(5000)&PREFER_WIFI));
    io.configured=1;
    go(MAIN,1); press(ACCEPT);
    assert((after(1)&PREFER_WIFI) && wifi==SCANNED);
    wifi=FAILED; wifi_problem=SCAN_FAILED;
    assert(!(after(1)&PREFER_WIFI) && network_status()==T_SCAN_FAILED);
    wifi_problem=LEASE_FAILED;
    assert(network_status()==T_DHCP_RETRY);
    wifi=WAIT_POWER;
    press(ACCEPT);
    assert(wifi==WAIT_POWER);
    press(BACK);
    assert(!(after(1)&PREFER_WIFI) && wifi==OFFLINE && prefs.transport==LINK_USB);
    go(INTERFACE,LINK_WIFI); press(ACCEPT);
    restart(1);
    before=writes;
    assert(prefs.transport==LINK_WIFI && (after(1)&PREFER_WIFI));
    hold(BACK); hold(NONE);
    assert(skip_wifi && !(after(5000)&PREFER_WIFI) && auto_scans==2);
    assert(writes==before && prefs.transport==LINK_WIFI);
    restart(1);
    assert(!skip_wifi && (after(3000)&PREFER_WIFI) && auto_scans==3);
    wifi=ONLINE; attempt=1;
    assert(!(after(1)&WIRELESS) && network_status()==T_DHCP);
    attempt=2;
    assert(!(after(1)&WIRELESS) && notice==T_DHCP_RETRY);
    dhcp=1;
    assert((after(1)&WIRELESS) && notice==T_WIFI_ON);
    session=1;
    assert((after(1)&WIRELESS) && notice==T_LAN_ON);
    session=dhcp=0;
    assert(!(after(1)&WIRELESS) && recent[0]==T_WIFI_OFF && recent[1]==T_LAN_OFF);
    wifi=WAIT_POWER;
    after(1); after(1000);
    assert(notice==T_CHECK_USB && notice_until && writes==before);
    memset(&prefs.wifi,0,sizeof prefs.wifi);
    prefs.transport=LINK_AUTO;
    go(INTERFACE,LINK_WIFI); press(ACCEPT);
    assert(view==NETWORKS && prefs.transport==LINK_WIFI && writes==before);
}
#endif
#if BOARD==2
static void test_redraw(void) {
    static uint8_t snapshot[W*H*3];
    uint8_t *header=pixels+3*((H-480)/2*W+18*W+28);
    for (enum page page=MAIN;page<=LANG;page++) {
        notice_until=0;
        drawn=CLOSED;
        go(page,0);
        paint();
        for (unsigned i=1;i<count();i++) {
            int scroll=page==LANG && i>=6;
            uint8_t saved=*header;
            *header^=0xff;
            cycle(1,count());
            paint();
            // A highlight change must leave the title alone.
            assert((*header==saved)==scroll);
            *header=saved;
            memcpy(snapshot,pixels,sizeof snapshot);
            drawn=CLOSED;
            paint();
            assert(!memcmp(snapshot,pixels,sizeof snapshot));
        }
    }
}
#endif
static void test_keys(void) {
#if BOARD==1
    test_stick_arming();
    struct j36_buttons b={0};
    // A held power key must not block Menu. Matrix keys take priority.
    assert(j36_sample(&b,0,0,1)==NONE);
    assert(j36_sample(&b,1u<<31,1,1)==MENU);
    assert(j36_sample(&b,1u<<29,1,0)==SELECT_LINK);
    assert(j36_sample(&b,0,1,1)==POWER);
    assert(j36_sample(&b,1u<<28,1,-1)==UP);
    assert(j36_sample(&b,1u<<27,1,-1)==DOWN);
    assert(j36_sample(&b,1u<<12,1,0)==ACCEPT);
    assert(j36_sample(&b,0,0,0)==NONE);
    assert(j36_sample(&b,0,1,0)==UP);
    unsigned before=pulses;
    tap(UP);
    assert(view==CLOSED && pulses==before);
    tap(MENU);
    assert(view==MAIN);
    tap(DOWN); tap(UP);
    assert(cursor==0 && pulses>before);
    hold(UP); assert(cursor==count()-1);
    for (unsigned i=0;i<5;i++) hold(UP);
    assert(cursor==count()-2); // held Up repeats
    hold(NONE); tap(DOWN); tap(DOWN); assert(!cursor);
    tap(MENU);
    tap(SELECT_LINK);
    assert(view==INTERFACE && cursor==LINK_USB);
    tap(BACK); tap(BACK);
    tap(DEL);
    assert(view==NETWORKS);
    tap(BACK); tap(BACK);
    tap(REVEAL);
    assert(view==NOTICES && messages);
    tap(BACK); tap(BACK);
#else
    assert(pixi_sample(1,1,0)==POWER && pixi_sample(1,2,0)==DOWN);
    assert(pixi_sample(1,0,1)==UP && pixi_sample(0,0,1)==SINGLE);
    tap(UP); assert(view==MAIN); tap(POWER);
    tap(SINGLE); assert(view==MAIN);
    tap(SINGLE); assert(cursor==1);
    for (unsigned i=0;i<12;i++) hold(SINGLE);
    hold(NONE);
    assert(view==NETWORKS);
    tap(POWER); tap(UP); tap(POWER);
#endif
    assert(view==CLOSED && actions==11);
}
int main(int argc,char **argv) {
    assert(argc==2);
    FILE *file=fopen(argv[1],"rb");
    assert(file);
    size_t n=fread(disk,1,sizeof disk,file);
    fclose(file);
    unsigned k,r;
    memcpy(&k,disk+8,4);
    memcpy(&r,disk+16,4);
    unsigned start=2048+((k+2047)&~2047);
    assert(start+r+1024<=n);
    record_lba=BOOT_SECTOR+(start+r)/512;
    memcpy(tag,disk+start+PREFIX+256,sizeof tag);
    assert(settings_load()==0 && !prefs.language);
#if BOARD==1
    test_dpad();
    test_idle_light();
#endif
    panel(&io,1);
    for (unsigned code=32;code<127;code++) test_glyph((char[]){code,0},code,1);
    test_glyph("É",0xc9,1);
    test_glyph("接",0x63a5,2);
    assert(!hold(POWER) && !hold(NONE)); // key held across boot
    assert(tap(POWER)&SHOWING);
    assert(hold(DOWN)&SHOWING);
    hold(DOWN);
    assert(cursor==1);
    hold(NONE);
    tap(DOWN);
    enum key choose=BOARD==2 ? POWER : ACCEPT;
    tap(choose);
    assert(view==LANG);
    tap(UP);
    assert(cursor==8);
    tap(choose);
    assert(view==MAIN && prefs.language==8 && writes==1);
    memset(&prefs,0,sizeof prefs);
    assert(!settings_load() && prefs.language==8);
    assert(!settings_save() && writes==1);
    prefs.language=3;
    assert(!settings_save() && writes==2);
    disk[start+r+50]^=1;
    assert(!settings_load() && prefs.language==8);
    disk[start+r]^=1;
    assert(settings_save()<0 && writes==2); // unrecognized destination
    disk[64]^=1;
    assert(settings_load()<0 && settings_save()<0 && writes==2);
    tap(DOWN); tap(choose);
    assert(view==INTERFACE && cursor==LINK_AUTO);
    tap(DOWN); tap(choose);
    assert(view==MAIN && prefs.transport==LINK_USB);
    tap(DOWN); tap(choose);
    assert(view==NOTICES && messages);
    tap(choose);
    tap(DOWN); tap(choose);
    assert(view==CONFIRM && !actions);
    tap(choose);
    assert(view==MAIN && !actions);
    for (unsigned i=0;i<5;i++) tap(DOWN);
    tap(choose); tap(DOWN); tap(choose);
    assert(actions==1);
    tap(UP); tap(choose); tap(DOWN); tap(choose);
    assert(actions==11);
    tap(DOWN); tap(choose);
    assert(view==NETWORKS);
#if BOARD==1
    tap(DOWN); tap(DOWN); tap(ACCEPT);
    assert(view==KEYBOARD);
    tap(RIGHT); assert(kb.col==1);
    tap(LEFT); assert(kb.col==0);
    tap(DOWN); assert(kb.row==1);
    tap(UP); assert(kb.row==0);
    tap(UP); assert(kb.row==3 && kb.col==0);
    tap(ACCEPT); assert(kb.page==NUMBERS);
    tap(SELECT_LINK); assert(kb.page==SYMBOLS);
    tap(DOWN); tap(ACCEPT); assert(!strcmp(password,"["));
    tap(DEL); tap(UP); tap(ACCEPT); tap(DOWN);
    tap(SELECT_LINK); tap(ACCEPT); tap(ACCEPT);
    assert(!strcmp(password,"Qq"));
    tap(REVEAL); assert(kb.reveal);
    tap(DEL); tap(DEL);
    for (unsigned i=0;i<8;i++) hold(SELECT_LINK);
    hold(NONE);
    assert(kb.caps && kb.shifted);
    tap(SELECT_LINK);
    assert(!kb.caps && !kb.shifted);
    for (unsigned i=0;i<8;i++) tap(ACCEPT);
    tap(START);
    assert(view==NETWORKS && !password[0]);
    for (int i=(H-16)*W;i<H*W;i++) assert(((uint32_t*)pixels)[i]==0xff0b1918u);
    tap(BACK);
#else
    tap(POWER);
    assert(view==MAIN); tap(UP);
#endif
    assert(tap(choose)&RESTORE);
    assert(!hold(NONE));
    io.configured=1;
    hold(NONE);
    assert(toast && notice==T_USB_ON);
    // Worker startup overwrites the screen on both controllers.
    memset(pixels,0,sizeof pixels);
    io.redraw=1;
    elapsed+=3500;
    hold(NONE);
    assert(toast && pixels[((H-480)/2*W+23*W+32)*(BOARD==1 ? 4 : 3)]);
    elapsed+=3100;
    assert(hold(NONE)&RESTORE);
    assert(!hold(NONE));
    test_keys();
#if BOARD==2
    test_redraw();
    assert(!pixels[W*H*3]);
#endif
    assert(!pixels[W*H*4]);
#if BOARD==1
    disk[64]^=1;
    disk[start+r]^=1;
    disk[start+r+50]^=1;
    assert(!settings_load());
    test_interfaces();
#endif
}
