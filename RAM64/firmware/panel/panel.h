// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
#pragma once
#include "api.h"
#include <string.h>
enum key { NONE, ACCEPT, BACK, DEL, REVEAL, UP, DOWN, LEFT, RIGHT, POWER, MENU, SELECT_LINK, START, SINGLE };
enum status { OFFLINE, BUSY, SCANNED, JOINING, ONLINE, FAILED, UNAVAILABLE, WAIT_POWER };
struct profile { char ssid[33]; uint8_t secure, pmk[32]; };
enum transport { LINK_AUTO, LINK_USB, LINK_WIFI };
// Append into the previously zero-filled bytes of the v1 record.
struct settings { uint8_t language; struct profile wifi; uint8_t transport; };
extern struct settings prefs;
extern struct controls *host;
extern uint32_t now_ms;
int settings_load(void);
int settings_save(void);
void hw_init(void);
uint32_t ticks_ms(void);
enum key sample_key(void);
void power_request(int reboot);
#if BOARD==1
#include "mt6592_wifi_hif.h"
extern mt6592_wifi_scan_result networks[20];
extern unsigned network_count;
extern enum status wifi;
enum wifi_problem { SCAN_FAILED, JOIN_FAILED, AUTH_FAILED, LEASE_FAILED, LINK_LOST };
extern enum wifi_problem wifi_problem;
void wifi_scan(int automatic);
void wifi_connect(unsigned index, const char *password);
void wifi_off(void);
void wifi_poll(void);
void network_poll(int active);
int network_ready(void);
int network_joined(void);
int network_dhcp_delayed(void);
int network_dhcp_expired(void);
unsigned network_dhcp_attempt(void);
int navigation_active(void);
#endif
