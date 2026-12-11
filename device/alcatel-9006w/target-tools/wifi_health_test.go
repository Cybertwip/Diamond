// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
//go:build linux

package main

import (
	"os"
	"path/filepath"
	"testing"
)

func fixtureWrite(t *testing.T, path, value string) {
	t.Helper()
	if err := os.MkdirAll(filepath.Dir(path), 0700); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(path, []byte(value), 0600); err != nil {
		t.Fatal(err)
	}
}

func TestWifiHealthRejectsCrashAndAmbiguousProcessor(t *testing.T) {
	root := t.TempDir()
	wifi := filepath.Join(root, "remoteproc1")
	fixtureWrite(t, filepath.Join(root, "remoteproc0/device/of_node/compatible"), "qcom,msm8916-mss-pil\x00")
	fixtureWrite(t, filepath.Join(wifi, "device/of_node/compatible"), "qcom,pronto-v2-pil\x00qcom,pronto\x00")
	fixtureWrite(t, filepath.Join(wifi, "recovery"), "disabled\n")
	fixtureWrite(t, filepath.Join(wifi, "state"), "running\n")
	got, err := wifiRemoteproc(root)
	if err != nil || got != wifi {
		t.Fatal(got, err)
	}
	if err := wifiProcessorReady(wifi); err != nil {
		t.Fatal(err)
	}
	fixtureWrite(t, filepath.Join(wifi, "recovery"), "enabled\n")
	if wifiProcessorReady(wifi) == nil {
		t.Fatal("recovery enabled accepted")
	}
	fixtureWrite(t, filepath.Join(wifi, "recovery"), "disabled\n")
	fixtureWrite(t, filepath.Join(wifi, "state"), "crashed\n")
	if wifiProcessorReady(wifi) == nil {
		t.Fatal("crashed accepted")
	}
	fixtureWrite(t, filepath.Join(root, "remoteproc2/device/of_node/compatible"), "qcom,pronto-v2-pil\x00")
	if _, err := wifiRemoteproc(root); err == nil {
		t.Fatal("ambiguous accepted")
	}
}

func TestWifiHealthRejectsRecreatedAndZeroAddressInterfaces(t *testing.T) {
	root := t.TempDir()
	iface := filepath.Join(root, "wlan0")
	fixtureWrite(t, filepath.Join(iface, "ifindex"), "46\n")
	fixtureWrite(t, filepath.Join(iface, "address"), "02:12:34:56:78:90\n")
	if !wifiLinkIdentity(root, "wlan0", []byte("46\n")) {
		t.Fatal("valid interface rejected")
	}
	fixtureWrite(t, filepath.Join(iface, "ifindex"), "47\n")
	if wifiLinkIdentity(root, "wlan0", []byte("46\n")) {
		t.Fatal("recreated interface accepted")
	}
	fixtureWrite(t, filepath.Join(iface, "address"), "00:00:00:00:00:00\n")
	if wifiLinkIdentity(root, "wlan0", []byte("47\n")) {
		t.Fatal("zero MAC accepted")
	}
}

func TestWifiStartupTraceRestoresMaskAndPreservesDeveloperSettings(t *testing.T) {
	path := filepath.Join(t.TempDir(), "debug_mask")
	fixtureWrite(t, path, "0\n")
	stop, ok := wifiStartupTrace(path)
	if !ok {
		t.Fatal("trace not enabled")
	}
	data, _ := os.ReadFile(path)
	if string(data) != "260\n" {
		t.Fatal(string(data))
	}
	stop()
	data, _ = os.ReadFile(path)
	if string(data) != "0\n" {
		t.Fatal("mask not restored")
	}
	fixtureWrite(t, path, "4\n")
	stop, ok = wifiStartupTrace(path)
	if ok {
		t.Fatal("developer setting overwritten")
	}
	stop()
	data, _ = os.ReadFile(path)
	if string(data) != "4\n" {
		t.Fatal("developer setting changed")
	}
}
