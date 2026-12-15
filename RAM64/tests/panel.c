#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#define PANEL_TEST
#define STORAGE_TEST
#include "storage.c"
#include "ui.c"

uint8_t tag[16];
static uint8_t disk[1024*1024];
static unsigned record_lba, writes, elapsed, actions;
static enum key held;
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
void hw_init(void) {}
void power_request(int rebooting) { actions+=rebooting ? 1 : 10; }
uint32_t ticks_ms(void) { return elapsed; }
enum key sample_key(void) { return held; }
#if BOARD==1
mt6592_wifi_scan_result networks[20];
unsigned network_count;
static unsigned auto_scans;
enum status wifi;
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
int network_ready(void) { return 0; }
#endif
static unsigned hold(enum key key) {
    held=key;
    unsigned flags=0;
    for (unsigned i=0;i<6;i++) { elapsed+=15; flags|=panel(&io,0); }
    return flags;
}
static unsigned tap(enum key key) { unsigned flags=hold(key); return flags|hold(NONE); }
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
    io.configured=0;
    assert(!(after(1)&PREFER_WIFI));
    assert(!(after(2999)&PREFER_WIFI));
    io.configured=1;
    assert(!(after(1)&PREFER_WIFI) && auto_scans==1);
    io.configured=0;
    assert(!(after(1)&PREFER_WIFI));
    assert((after(3000)&PREFER_WIFI) && auto_scans==2 && writes==before);
    go(INTERFACE,LINK_USB); press(ACCEPT);
    restart(0);
    assert(prefs.transport==LINK_USB && !(after(5000)&PREFER_WIFI));
    io.configured=1;
    go(MAIN,1); press(ACCEPT);
    assert((after(1)&PREFER_WIFI) && wifi==SCANNED);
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
    wifi=WAIT_POWER;
    after(1); after(1000);
    assert(notice==T_CHECK_USB && notice_until && writes==before);
}
#endif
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
    panel(&io,1);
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
    assert(view==CONFIRM && !actions);
    tap(choose);
    assert(view==MAIN && !actions);
    for (unsigned i=0;i<4;i++) tap(DOWN);
    tap(choose); tap(DOWN); tap(choose);
    assert(actions==1);
    tap(UP); tap(choose); tap(DOWN); tap(choose);
    assert(actions==11);
    tap(DOWN); tap(choose);
    assert(view==NETWORKS);
#if BOARD==1
    tap(DOWN); tap(DOWN); tap(ACCEPT);
    assert(view==KEYBOARD);
    for (unsigned i=0;i<8;i++) tap(ACCEPT);
    tap(LEFT); tap(ACCEPT);
    assert(view==NETWORKS && !password[0]);
    tap(BACK);
#else
    tap(POWER);
    assert(view==MAIN); tap(UP);
#endif
    assert(tap(choose)&RESTORE);
    assert(!hold(NONE));
    io.configured=1;
    hold(NONE);
    assert(toast);
    elapsed+=2300;
    assert(hold(NONE)&RESTORE);
    assert(!hold(NONE));
    assert(!pixels[W*H*4]);
#if BOARD==1
    disk[64]^=1;
    disk[start+r]^=1;
    disk[start+r+50]^=1;
    assert(!settings_load());
    test_interfaces();
#endif
}
