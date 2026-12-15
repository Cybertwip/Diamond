// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
#include "panel.h"
#include "mt6592_wifi_sdio.h"
#include "mt6592_wifi_wmt.h"
#include "mt6592_wifi_crypto.h"

extern const uint8_t patch1[],patch1_end[],patch0[],patch0_end[],fw[],fw_end[];
void minos_machine64_io_yield(void);
void notify_save_failed(void);
mt6592_wifi_scan_result networks[20];
unsigned network_count;
enum status wifi;
static unsigned loaded,automatic,stage,deadline,retry;
static struct profile pending;

void wifi_off(void) {
    if (loaded) mt6592_wifi_hif_abort_association();
    network_poll(0);
    memset(&pending,0,sizeof pending);
    wifi=OFFLINE;
    network_count=stage=automatic=retry=0;
}
void wifi_scan(int reconnect) {
    wifi_off();
    automatic=reconnect;
    wifi=BUSY;
    stage=loaded ? 6 : 1;
}
static void fail(void) {
    wifi=loaded ? FAILED : UNAVAILABLE;
    if (automatic && loaded) retry=now_ms+30000;
    memset(&pending,0,sizeof pending);
}
static void associate(void) {
    if (mt6592_wifi_hif_auth_associate(pending.ssid,pending.secure ? pending.pmk : NULL)) {
        fail(); return;
    }
    wifi=JOINING;
    deadline=now_ms+20000;
}
void wifi_connect(unsigned index,const char *password) {
    if (index>=network_count) return;
    mt6592_wifi_scan_result target=networks[index];
    wifi_off();
    memcpy(pending.ssid,target.ssid,sizeof target.ssid);
    pending.secure=target.encrypted;
    if (pending.secure && (!password || mt6592_wifi_pbkdf2_sha1(password,(uint8_t *)pending.ssid,
            strlen(pending.ssid),pending.pmk,minos_machine64_io_yield))) {
        fail(); return;
    }
    associate();
}
static int startup(void) {
    switch (stage++) {
    case 1: return mt6592_wifi_sdio_bind();
    case 2: return mt6592_wifi_wmt_load_patch(patch1,patch1_end-patch1);
    case 3: return mt6592_wifi_wmt_load_patch(patch0,patch0_end-patch0);
    case 4: return !mt6592_wifi_wmt_get_state()->ready || mt6592_wifi_hif_bind();
    case 5:
        mt6592_wifi_hif_set_defer_start(0);
        if (mt6592_wifi_hif_load_firmware(fw,fw_end-fw)) return -1;
        loaded=1;
        return 0;
    default:
        stage=0;
        deadline=now_ms+20000;
        return mt6592_wifi_hif_start_scan(1);
    }
}
void wifi_poll(void) {
    static uint32_t last;
    if (wifi==OFFLINE || now_ms==last) return;
    last=now_ms;
    if (retry && (int32_t)(now_ms-retry)>=0) { wifi_scan(1); return; }
    if (wifi==BUSY && stage) { if (startup()) fail(); return; }
    if (wifi==BUSY || wifi==JOINING) {
        if (mt6592_wifi_hif_poll()<0 || (int32_t)(now_ms-deadline)>=0) { fail(); return; }
        const mt6592_wifi_hif_state *s=mt6592_wifi_hif_get_state();
        if (wifi==BUSY && !s->scan_active) {
            network_count=mt6592_wifi_hif_get_scan_results(networks,20);
            wifi=SCANNED;
            if (automatic) { pending=prefs.wifi; associate(); }
        } else if (wifi==JOINING) {
            if (mt6592_wifi_hif_net_ready()) {
                wifi=ONLINE;
                if (!automatic) {
                    prefs.wifi=pending;
                    if (settings_save()) notify_save_failed();
                }
                automatic=1;
                memset(&pending,0,sizeof pending);
            } else if (s->assoc_phase==WIFI_ASSOC_FAILED) fail();
        }
    }
    if (wifi==ONLINE) {
        network_poll(1);
        if (!mt6592_wifi_hif_net_ready()) { network_poll(0); fail(); }
    }
}
