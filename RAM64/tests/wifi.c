// Run the actual join and reconnection logic against a simulated MT6592.
#include <assert.h>
#include "../firmware/panel/wifi.c"
const uint8_t patch1[]={1},patch1_end[]={0},patch0[]={0},patch0_end[]={0},fw[]={7},fw_end[]={0};
static mt6592_wifi_hif_state state;
static mt6592_wifi_wmt_state wmt={.ready=1};
static unsigned scans,saves,associated,joined,attempts,encrypted=1;
struct settings prefs;
uint32_t now_ms;
void minos_machine64_io_yield(void) {}
void notify_save_failed(void) { assert(0); }
int settings_save(void) { saves++; return 0; }
int mt6592_wifi_sdio_bind(void) {return 0;}
int mt6592_wifi_wmt_load_patch(const void *p,uint32_t len) {
    (void)len;
    assert(p==(scans++ ? patch0 : patch1));
    return 0;
}
const mt6592_wifi_wmt_state *mt6592_wifi_wmt_get_state(void) {return &wmt;}
int mt6592_wifi_hif_bind(void) {return 0;}
int mt6592_wifi_hif_abort_association(void) {associated=0;return 0;}
int mt6592_wifi_hif_poll(void) {return 0;}
const mt6592_wifi_hif_state *mt6592_wifi_hif_get_state(void) {return &state;}
void mt6592_wifi_hif_set_defer_start(int defer) {assert(!defer);}
int mt6592_wifi_hif_load_firmware(const void *p,uint32_t n) {(void)n;assert(p==fw);return 0;}
int mt6592_wifi_hif_start_scan(int active) {assert(active);return 0;}
uint32_t mt6592_wifi_hif_get_scan_results(mt6592_wifi_scan_result *out,uint32_t max) {
    assert(max); strcpy(out->ssid,"IEEE"); out->encrypted=encrypted; return 1;
}
int mt6592_wifi_hif_auth_associate(const char *ssid,const uint8_t *pmk) {
    attempts++;
    assert(!strcmp(ssid,"IEEE"));
    if ((pmk!=NULL)!=encrypted) return -1;
    if (pmk) {
        static const uint8_t expected[]={0xf4,0x2c,0x6f,0xc5,0x2d,0xf0,0xeb,0xef};
        assert(!memcmp(pmk,expected,sizeof expected));
    }
    return 0;
}
int mt6592_wifi_hif_net_ready(void) {return associated;}
void network_poll(int active) {joined=active;}
static void tick(void) { now_ms++; wifi_poll(); }
int main(void) {
    wifi_scan(0);
    for (unsigned i=0;i<7;i++) tick();
    assert(scans==2 && wifi==SCANNED && network_count==1 && !saves);
    wifi_connect(0,"password");
    tick();
    assert(wifi==JOINING && !saves);
    associated=1; tick();
    assert(wifi==ONLINE && joined && saves==1 && prefs.wifi.secure);
    associated=0; tick();
    assert(wifi==FAILED && !joined);
    now_ms+=30000;
    tick(); tick(); tick();
    assert(wifi==JOINING && attempts==2);
    associated=1; tick();
    assert(saves==1 && wifi==ONLINE);
    wifi_off();
    assert(!joined && wifi==OFFLINE);
    encrypted=0;
    wifi_scan(1); tick(); tick();
    assert(wifi==FAILED && !joined && saves==1);
    wifi_scan(0); tick(); tick(); wifi_connect(0,NULL);
    associated=1; tick();
    assert(joined && wifi==ONLINE && !prefs.wifi.secure && saves==2);
}
