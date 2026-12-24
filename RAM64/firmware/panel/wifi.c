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
enum wifi_problem wifi_problem;
static unsigned loaded,automatic,stage,deadline,retry;
static unsigned misses,resume_join;
static struct profile pending;
enum { BIND=1, PATCH1, PATCH0, HIF, FIRMWARE, SCAN, ASSOCIATE, DISCONNECT };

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
    // The lower hold threshold is only for an existing radio operation.
    // Each new startup stage, including calibration, needs startup margin.
    if (mv < (samples==STABLE_SAMPLES && !new_stage ? HOLD_MV : START_MV)) {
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
    network_count=stage=automatic=retry=resume_join=0;
    samples=sampled=0;
}
void wifi_scan(int reconnect) {
    // Rescan can arrive during USB enumeration or while the supply is
    // recovering. Defer even the old link's teardown until power is stable.
    if (!reconnect || wifi!=FAILED) misses=0;
    memset(&pending,0,sizeof pending);
    samples=sampled=network_count=resume_join=0;
    automatic=reconnect;
    wifi=BUSY;
    stage=loaded ? DISCONNECT : BIND;
}
static void fail(enum wifi_problem reason) {
    wifi_problem=reason;
    wifi=loaded ? FAILED : UNAVAILABLE;
    if (automatic && loaded) {
        const unsigned delays[]={3000,10000,30000};
        retry=now_ms+delays[misses];
        if (misses<2) ++misses;
    }
    resume_join=0;
    memset(&pending,0,sizeof pending);
}
static void associate(void) {
    if (mt6592_wifi_hif_auth_associate(pending.ssid,pending.secure ? pending.pmk : NULL)) {
        fail(JOIN_FAILED); return;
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
        fail(AUTH_FAILED); return;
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
    case DISCONNECT:
        network_poll(0);
        mt6592_wifi_hif_abort_association();
        stage=SCAN;
        return 0;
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
                // Resume a manual join from its derived profile after a fresh
                // scan. Never save a profile until the radio confirms it.
                resume_join=wifi==JOINING && !automatic;
                // Do not initiate a teardown burst (TCP reset, lease
                // release and radio commands) while input is weak or USB
                // suspended. No network callbacks run in WAIT_POWER.
                network_count=0;
                stage=DISCONNECT;
            }
            wifi=WAIT_POWER;
        }
        return;
    }
    if (wifi==WAIT_POWER) wifi=BUSY;
    if (wifi==BUSY && stage) { if (startup()) fail(SCAN_FAILED); return; }
    if (wifi==BUSY || wifi==JOINING) {
        int result=mt6592_wifi_hif_poll();
        const mt6592_wifi_hif_state *s=mt6592_wifi_hif_get_state();
        // A missing SCAN_DONE can leave valid beacons in the driver's
        // completed scan. Never reuse stale data after a transport error.
        int partial=wifi==BUSY && !s->scan_active && s->scan_end_reason==SCAN_END_TIMEOUT && s->scan_result_count;
        if (!partial && (result<0 || (int32_t)(now_ms-deadline)>=0)) {
            fail(wifi==BUSY ? SCAN_FAILED : JOIN_FAILED); return;
        }
        if (wifi==BUSY && !s->scan_active) {
            if (!partial && s->scan_end_reason!=SCAN_END_DONE) { fail(SCAN_FAILED); return; }
            network_count=mt6592_wifi_hif_get_scan_results(networks,20);
            wifi=SCANNED;
            if (automatic || resume_join) {
                if (automatic) pending=prefs.wifi;
                resume_join=0;
                network_count=0;
                stage=ASSOCIATE;
                wifi=BUSY;
            }
        } else if (wifi==JOINING) {
            if (mt6592_wifi_hif_net_ready()) {
                wifi=ONLINE;
                if (!automatic) {
                    prefs.wifi=pending;
                    if (prefs.transport==LINK_USB) prefs.transport=LINK_AUTO;
                    if (settings_save()) notify_save_failed();
                }
                automatic=1;
                memset(&pending,0,sizeof pending);
            } else if (s->assoc_phase==WIFI_ASSOC_FAILED) fail(JOIN_FAILED);
        }
    }
    if (wifi==ONLINE) {
        network_poll(1);
        int expired=network_dhcp_expired();
        if (!mt6592_wifi_hif_net_ready() || expired) {
            network_poll(0);
            mt6592_wifi_hif_abort_association();
            fail(expired ? LEASE_FAILED : LINK_LOST);
        } else if (network_ready()) misses=0;
    }
}
