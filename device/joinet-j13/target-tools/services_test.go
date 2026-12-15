// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package main

import (
	"crypto/ed25519"
	"crypto/rand"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"os"
	"path/filepath"
	"strings"
	"testing"
)

func TestPairingRequiresProofAndTap(t *testing.T) {
	pub, priv, err := ed25519.GenerateKey(rand.Reader)
	if err != nil {
		t.Fatal(err)
	}
	key := ""
	allow := make(chan bool, 1)
	session := debugSession{trusted: &key, read: func(string) string { return "ok" }, consent: func(k, s string) <-chan bool {
		if k != string(pub) || s != "Mac" {
			t.Fatal("prompt does not match host")
		}
		return allow
	}}
	command := func(cmd, expected string, ok bool) {
		t.Helper()
		if body, status := session.reply(cmd); status != ok || (ok && body != expected) {
			t.Fatalf("%s => %q, %t", cmd, body, status)
		}
	}
	command("status", "", false)
	command("pair Mac", "", false)
	prove := func() string {
		challenge, _ := session.reply("challenge")
		nonce, _ := hex.DecodeString(challenge)
		return fmt.Sprintf("prove %x %x", pub, ed25519.Sign(priv, signedChallenge(nonce)))
	}
	first := prove()
	command(first, "unpaired", true)
	command(first, "", false)
	command(prove(), "unpaired", true)
	command("pair Mac", "pending", true)
	command("pair-result", "pending", true)
	command("status", "", false)
	allow <- false
	command("pair-result", "", false)
	command(prove(), "unpaired", true)
	command("pair Mac", "pending", true)
	allow <- true
	command("pair-result", "paired for this boot", true)
	command("hello", "Diamond J13 debug 1\n", true)
	command("status", "", false)
	command(prove(), "trusted", true)
	command("status", "ok", true)
	command("run sh", "", false)
	command("unpair", "Unpaired\n", true)
	command("status", "", false)
}

func TestUSBSelectionAndPCIsolation(t *testing.T) {
	for _, v := range []string{"", "123 debug", "12 debug extra", "12 wrong", "12 gip", "12 /dev/actd"} {
		if _, err := usbRequest("12", v); err == nil {
			t.Fatal(v)
		}
	}
	if v, err := usbRequest("12", "12 pc\n"); err != nil || v != "pc" {
		t.Fatal(v, err)
	}
	g := gadget{root: t.TempDir() + "/"}
	os.Mkdir(g.root+"f_acm", 0700)
	for _, file := range []string{"enable", "functions", "iProduct", "idProduct", "idVendor", "f_acm/instances"} {
		os.WriteFile(filepath.Join(g.root, file), nil, 0600)
	}
	if err := g.configure("debug"); err != nil {
		t.Fatal(err)
	}
	if field(g.root+"functions") != "acm" || field(g.root+"iProduct") != "Diamond-J13-Debug" || field(g.root+"f_acm/instances") != "1" {
		t.Fatal("bad debug gadget")
	}
	if err := g.configure("pc"); err == nil || field(g.root+"enable") != "0" {
		t.Fatal("no LUN should fail closed")
	}
	b := diagnosticDisk(strings.Repeat("Z", 513))
	if len(b) != 4194304 || string(b[510:512]) != "\x55\xaa" || b[516] != 3 || b[518] != 255 ||
		string(b[65*512+32:65*512+43]) != "STATUS  TXT" || b[68*512] != 'Z' {
		t.Fatal("invalid FAT disk")
	}
}
func TestRadio(t *testing.T) {
	aps := parseScan("header\nmac\t2437\t-70\t[WPA2-PSK-CCMP][ESS]\tHello\\x20there\nmac\t2412\t-48\t[WPA2-PSK-CCMP][ESS]\tHello there\nmac\t2412\t-88\t[WEP][ESS]\tLegacy\nmac\t2412\t-60\t[ESS]\tCafe\n")
	if len(aps) != 3 || aps[0].SSID != "Hello there" || aps[0].DBM != -48 || aps[1].Security != "open" || aps[2].Security != "unsupported" {
		t.Fatal(aps)
	}
	pmk, e := (action{Security: "wpa-psk", Hex: "49454545", Password: "password"}).key()
	if e != nil || pmk != "f42c6fc52df0ebef9ebb4b90b38a5f902e83fe1b135a70e23aed762e9710a12e" {
		t.Fatal("WPA2 PMK mismatch")
	}
	w := wifiService{available: true, networks: aps, jobs: make(chan action, 1), ops: []map[string]string{}, addresses: []string{}}
	a := action{ID: "job", Action: "connect", Hex: aps[0].Hex, Security: "open"}
	if _, e := w.request("wifi.action", a); e == nil {
		t.Fatal("security downgrade accepted")
	}
	a.Security = "wpa-psk"
	a.Password = "some secret password"
	if _, e := w.request("wifi.action", a); e != nil {
		t.Fatal(e)
	}
	w.request("wifi.action", a)
	if len(w.jobs) != 1 || len(w.ops) != 1 {
		t.Fatal("duplicate scheduled")
	}
	snap, _ := w.request("wifi.snapshot", action{})
	w.ops[0] = map[string]string{"state": "finished"}
	if snap.(map[string]any)["operations"].([]map[string]string)[0]["state"] != "queued" {
		t.Fatal("operation changed after snapshot")
	}
	if associated("ssid=wpa_state=COMPLETED\nwpa_state=DISCONNECTED") || !associated("wpa_state=COMPLETED\n") {
		t.Fatal("association must use the state field")
	}
	raw, _ := json.Marshal(snap)
	if strings.Contains(string(raw), "password") || strings.Contains(string(raw), "null") {
		t.Fatal("snapshot leaks or missing lists")
	}
}

func TestWEXTNetworkIdentityAndQuality(t *testing.T) {
	points := parseScan("mac\t2437\t80\t[ESS]\tCafe\nmac\t2412\t210\t[WPA2-PSK-CCMP][ESS]\tCaf\\xc3\\xa9\nmac\t2462\t-72\t[ESS]\tCaf\\xc3\\xa9\n")
	if len(points) != 3 || points[0].SSID != "Café" || points[0].DBM != -46 || points[1].DBM != -72 || points[2].DBM != 0 {
		t.Fatal(points)
	}
	ssid, security := activeNetwork("ssid=Caf\\xc3\\xa9\nkey_mgmt=WPA2-PSK\nwpa_state=COMPLETED\n")
	if ssid != points[0].Hex || security != points[0].Security || security == points[1].Security {
		t.Fatal("ambiguous associated network", ssid, security)
	}
	if got, ok := decodeSSID(`a\\e\eb`); !ok || got != "a\\e\x1bb" {
		t.Fatalf("incorrect SSID escape %q", got)
	}
}

func TestSupplicantExitClearsPendingWork(t *testing.T) {
	w := wifiService{available: true, jobs: make(chan action, 1), networks: []accessPoint{{Hex: "abcd", Security: "wpa-psk", Connected: true}}, addresses: []string{"192.0.2.1"}}
	if _, err := w.request("wifi.action", action{ID: "1", Action: "connect", Hex: "abcd", Security: "wpa-psk", Password: "test only"}); err != nil {
		t.Fatal(err)
	}
	w.restarting()
	if w.available || w.busy || len(w.jobs) != 0 || len(w.networks) != 0 || len(w.addresses) != 0 || w.ops[0]["state"] != "failed" {
		t.Fatal("stale supplicant state")
	}
	w.available = true
	if _, err := w.request("wifi.action", action{ID: "2", Action: "scan"}); err != nil {
		t.Fatal(err)
	}
}
