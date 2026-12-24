// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
#include "panel.h"
#include "mt6592_wifi_sdio.h"
#include "mt6592_wifi_wmt.h"
#include "mt6592_wifi_crypto.h"

extern const uint8_t patch1[],patch1_end[],patch0[],patch0_end[],fw[],fw_end[];
void minos_machine64_io_yield(void);
void notify_save_failed(void);
int lk_j36_charger_input_mv(void);
mt6592_wifi_scan_result networks[20];
unsigned network_count;
enum status wifi;
static unsigned loaded,automatic,stage,deadline,retry;
static struct profile pending;
enum { BIND=1, PATCH1, PATCH0, HIF, FIRMWARE, SCAN, ASSOCIATE };

// Match the charger-class VCHR window used by Diamond's J36 PMIC driver.
// Keep the USB port in peripheral mode. CHRIN is valid on a power-only
// cable too, so an address or SET_CONFIGURATION is never a prerequisite.
enum { START_MV=4600, HOLD_MV=4400, PERIOD_MS=125, STABLE_SAMPLES=5 };
static unsigned samples, sampled, last_sample;
static int power_ready(int new_stage) {
    if (host->power_blocked) {
        sampled=samples=0;
        return -1;
    }
    if (sampled && now_ms-last_sample<PERIOD_MS) {
        if (samples==0) return -1;
        return samples==STABLE_SAMPLES && !new_stage;
    }
    last_sample=now_ms;
    sampled=1;
    int mv=lk_j36_charger_input_mv();
    // Keep low-water and fault counters across reconnects until a new boot.
    // Count missing input separately from conversion errors and low voltage.
    host->input_mv=mv>0 ? (unsigned)mv : 0;
    if (mv<0) ++host->adc_errors;
    if (mv>0) {
        if (!host->min_mv || (unsigned)mv<host->min_mv) host->min_mv=(unsigned)mv;
        if (mv<HOLD_MV) ++host->weak_samples;
    }
    if (mv < (samples==STABLE_SAMPLES ? HOLD_MV : START_MV)) {
        samples=0;
        return -1;
    }
    if (samples<STABLE_SAMPLES) ++samples;
    return samples==STABLE_SAMPLES;
}

void wifi_off(void) {
    if (loaded) mt6592_wifi_hif_abort_association();
    network_poll(0);
    memset(&pending,0,sizeof pending);
    wifi=OFFLINE;
    network_count=stage=automatic=retry=0;
    samples=sampled=0;
}
void wifi_scan(int reconnect) {
    wifi_off();
    automatic=reconnect;
    wifi=BUSY;
    stage=loaded ? SCAN : BIND;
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
    // The key derivation can take longer than a supply sample. Recheck
    // input before the first transmission.
    stage=ASSOCIATE;
    wifi=BUSY;
}
static int startup(void) {
    // Each step consumes a fresh sample. In particular WMT calibration,
    // the VCN33_WIFI handoff and WLAN startup run on separate passes.
    switch (stage++) {
    case BIND: return mt6592_wifi_sdio_bind();
    case PATCH1: return mt6592_wifi_wmt_load_patch(patch1,patch1_end-patch1);
    case PATCH0: return mt6592_wifi_wmt_load_patch(patch0,patch0_end-patch0);
    case HIF:
        return !mt6592_wifi_wmt_get_state()->ready || mt6592_wifi_hif_bind() ||
               !mt6592_wifi_sdio_get_state()->wifi_rail_ready;
    case FIRMWARE:
        mt6592_wifi_hif_set_defer_start(0);
        if (mt6592_wifi_hif_load_firmware(fw,fw_end-fw) ||
            mt6592_wifi_hif_get_state()->adie_probe_state!=ADIE_PROBE_RAN) return -1;
        loaded=1;
        return 0;
    case SCAN:
        stage=0;
        deadline=now_ms+20000;
        return mt6592_wifi_hif_start_scan(0); // listen for beacons, no probe bursts
    case ASSOCIATE:
        stage=0;
        associate();
        return 0;
    default: return -1;
    }
}
void wifi_poll(void) {
    static uint32_t last;
    if (wifi==OFFLINE || wifi==UNAVAILABLE || wifi==SCANNED || now_ms==last) return;
    last=now_ms;
    if (wifi==FAILED) {
        if (automatic && loaded && (int32_t)(now_ms-retry)>=0) wifi_scan(1);
        return;
    }
    int ready=power_ready(stage!=0);
    if (ready<=0) {
        if (ready<0 && wifi!=WAIT_POWER) {
            if (wifi==JOINING || wifi==ONLINE) {
                // Quiesce the session without forgetting the saved profile or
                // toggling the PA rail under a live WLAN firmware.
                mt6592_wifi_hif_abort_association();
                network_poll(0);
                memset(&pending,0,sizeof pending);
                network_count=0;
                stage=SCAN;
            }
            wifi=WAIT_POWER;
        }
        return;
    }
    if (wifi==WAIT_POWER) wifi=BUSY;
    if (wifi==BUSY && stage) { if (startup()) fail(); return; }
    if (wifi==BUSY || wifi==JOINING) {
        if (mt6592_wifi_hif_poll()<0 || (int32_t)(now_ms-deadline)>=0) { fail(); return; }
        const mt6592_wifi_hif_state *s=mt6592_wifi_hif_get_state();
        if (wifi==BUSY && !s->scan_active) {
            if (s->scan_end_reason!=SCAN_END_DONE) { fail(); return; }
            network_count=mt6592_wifi_hif_get_scan_results(networks,20);
            wifi=SCANNED;
            if (automatic) {
                pending=prefs.wifi;
                network_count=0;
                stage=ASSOCIATE;
                wifi=BUSY;
            }
        } else if (wifi==JOINING) {
            if (mt6592_wifi_hif_net_ready()) {
                wifi=ONLINE;
                if (!automatic) {
                    prefs.wifi=pending;
                    prefs.transport=LINK_WIFI;
                    if (settings_save()) notify_save_failed();
                }
                automatic=1;
                memset(&pending,0,sizeof pending);
            } else if (s->assoc_phase==WIFI_ASSOC_FAILED) fail();
        }
    }
    if (wifi==ONLINE) {
        network_poll(1);
        if (!mt6592_wifi_hif_net_ready() || network_dhcp_expired()) {
            network_poll(0);
            mt6592_wifi_hif_abort_association();
            fail();
        }
    }
}
