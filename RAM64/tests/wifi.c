// Run the actual join and reconnection logic against a simulated MT6592.
#include <assert.h>
#include "../firmware/panel/wifi.c"
const uint8_t patch1[]={1},patch1_end[]={0},patch0[]={0},patch0_end[]={0},fw[]={7},fw_end[]={0};
static mt6592_wifi_hif_state state={.adie_probe_state=ADIE_PROBE_RAN,.scan_end_reason=SCAN_END_DONE};
static mt6592_wifi_sdio_state sdio={.wifi_rail_ready=1};
static mt6592_wifi_wmt_state wmt={.ready=1};
static unsigned scans,binds,patches,loads,saves,associated,joined,attempts,encrypted=1;
static int supply_mv,no_lease,aborts,poll_error;
static struct controls controls;
struct controls *host=&controls;
struct settings prefs;
uint32_t now_ms;
int lk_j36_charger_input_mv(void) { return supply_mv; }
void minos_machine64_io_yield(void) {}
void notify_save_failed(void) { assert(0); }
int settings_save(void) { saves++; return 0; }
int mt6592_wifi_sdio_bind(void) {binds++; return 0;}
const mt6592_wifi_sdio_state *mt6592_wifi_sdio_get_state(void) {return &sdio;}
int mt6592_wifi_wmt_load_patch(const void *p,uint32_t len) {
    (void)len;
    assert(p==(patches++%2 ? patch0 : patch1));
    return 0;
}
const mt6592_wifi_wmt_state *mt6592_wifi_wmt_get_state(void) {return &wmt;}
int mt6592_wifi_hif_bind(void) {return 0;}
int mt6592_wifi_hif_abort_association(void) {aborts++;associated=0;return 0;}
int mt6592_wifi_hif_poll(void) {return poll_error;}
const mt6592_wifi_hif_state *mt6592_wifi_hif_get_state(void) {return &state;}
void mt6592_wifi_hif_set_defer_start(int defer) {assert(!defer);}
int mt6592_wifi_hif_load_firmware(const void *p,uint32_t n) {(void)n;assert(p==fw);loads++;return 0;}
int mt6592_wifi_hif_start_scan(int active) {assert(!active);scans++;return 0;}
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
int network_dhcp_expired(void) {return no_lease;}
int network_ready(void) {return joined && !no_lease;}
void network_poll(int active) {joined=active;}
static void tick(void) { now_ms+=PERIOD_MS; wifi_poll(); }
static void until(enum status target) {
    for (unsigned i=0;i<24 && wifi!=target;i++) tick();
    assert(wifi==target);
}
int main(void) {
    // A powered port with no data host must work. Missing CHRDET, a PMIC
    // read error, and a weak input must not start the radio.
    wifi_scan(0);
    tick(); supply_mv=-1; tick(); supply_mv=4599;
    for (unsigned i=0;i<10;i++) tick();
    assert(!binds && wifi==WAIT_POWER);
    assert(host->adc_errors==1 && host->min_mv==4599 && host->weak_samples==0);
    supply_mv=4950;
    for (unsigned i=0;i<4;i++) tick();
    assert(!binds);
    host->power_blocked=1; tick(); host->power_blocked=0;
    for (unsigned i=0;i<4;i++) tick();
    assert(!binds);
    tick(); assert(binds==1 && patches==0);
    supply_mv=4500; tick();
    assert(wifi==WAIT_POWER && patches==0); // good enough to hold, not to start
    supply_mv=4300; tick();
    assert(wifi==WAIT_POWER && patches==0);
    assert(host->min_mv==4300 && host->weak_samples==1);
    supply_mv=4900;
    sdio.wifi_rail_ready=0;
    until(UNAVAILABLE);
    assert(patches==2 && !loads && !scans);
    sdio.wifi_rail_ready=1;
    state.adie_probe_state=ADIE_PROBE_TIMEOUT;
    wifi_scan(0); until(UNAVAILABLE);
    assert(loads==1 && !scans);
    state.adie_probe_state=ADIE_PROBE_RAN;
    wifi_scan(0); until(SCANNED);
    assert(!host->configured && scans==1 && network_count==1 && !saves);
    wifi_connect(0,"password");
    supply_mv=0; tick();
    assert(!attempts && wifi==WAIT_POWER);
    supply_mv=4900; until(JOINING);
    assert(!saves);
    associated=1; tick();
    assert(wifi==ONLINE && joined && saves==1 && prefs.wifi.secure && prefs.transport==LINK_AUTO);
    assert(host->input_mv==4900 && host->min_mv==4300);
    supply_mv=4500; tick(); assert(joined); // hysteresis
    int held=aborts;
    supply_mv=4399; tick();
    assert(wifi==WAIT_POWER && aborts==held && saves==1);
    for (int i=0;i<12;i++) tick();
    assert(aborts==held && wifi==WAIT_POWER);
    supply_mv=4900;
    for (int i=0;i<4;i++) tick();
    assert(aborts==held);
    tick();
    assert(aborts==held+1 && !joined && !associated);
    supply_mv=4900; until(JOINING);
    associated=1; tick();
    assert(joined && saves==1);
    associated=0; tick();
    assert(wifi==FAILED && !joined);
    now_ms+=2800; tick();
    assert(wifi==FAILED && wifi_problem==LINK_LOST);
    until(JOINING);
    assert(attempts==3);
    associated=1; tick();
    assert(saves==1 && wifi==ONLINE);
    wifi_off();
    assert(!joined && wifi==OFFLINE);
    encrypted=0;
    host->configured=1;
    wifi_scan(1); until(FAILED);
    assert(wifi==FAILED && !joined && saves==1);
    wifi_scan(0); until(SCANNED); wifi_connect(0,NULL); until(JOINING);
    associated=1; tick();
    assert(joined && wifi==ONLINE && !prefs.wifi.secure && saves==2);
    // An association without a lease must eventually release the radio
    // and rejoin the saved network. No additional flash writes are needed.
    no_lease=1; tick();
    assert(!associated && !joined && wifi==FAILED && wifi_problem==LEASE_FAILED);
    no_lease=0; now_ms+=30000;
    until(JOINING);
    associated=1; tick();
    assert(joined && wifi==ONLINE && saves==2);
    // A rescan must not touch the old association before power settles.
    int old=aborts;
    unsigned before=scans;
    host->power_blocked=1;
    wifi_scan(0);
    for (int i=0;i<10;i++) tick();
    assert(wifi==WAIT_POWER && aborts==old && scans==before);
    host->power_blocked=0;
    for (int i=0;i<4;i++) tick();
    assert(aborts==old && scans==before);
    tick(); assert(aborts==old+1 && scans==before);
    tick(); assert(scans==before+1);
    state.scan_end_reason=SCAN_END_TIMEOUT;
    state.scan_result_count=1;
    poll_error=-1;
    tick(); assert(wifi==SCANNED && network_count==1);
    state.scan_end_reason=SCAN_END_ABNORMAL;
    wifi_scan(0); until(FAILED);
    assert(wifi_problem==SCAN_FAILED && network_count==0);
    poll_error=0;
    state.scan_end_reason=SCAN_END_DONE;
    prefs.transport=LINK_WIFI;
    wifi_scan(0); until(SCANNED); wifi_connect(0,NULL); until(JOINING);
    supply_mv=4200; tick();
    assert(wifi==WAIT_POWER && saves==2);
    supply_mv=4900; until(JOINING);
    associated=1; tick();
    assert(joined && saves==3 && prefs.transport==LINK_WIFI);
}
