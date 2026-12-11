// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
//go:build linux

package main

import (
	"context"
	"errors"
	"net"
	"os"
	"path/filepath"
	"testing"
)

func TestWifiAddressRejectsZeroMulticastAndPartialFormats(t *testing.T) {
	for _, value := range []string{"", "00:00:00:00:00:00", "ff:ff:ff:ff:ff:ff", "01:23:45:67:89:ab", "12:34:56:78:90", "1234.5678.9012", "12:34:56:78:90:ab:cd:ef", "12:34:56:78:90:ab extra", "12:34:56:78:90:ab\x00"} {
		if _, err := wifiUnicastAddress([]byte(value)); err == nil {
			t.Fatalf("accepted invalid address %q", value)
		}
	}
	for _, value := range []string{"00:12:34:56:78:90\n", "02:12:34:56:78:90", "AA:BB:CC:DD:EE:FF"} {
		if _, err := wifiUnicastAddress([]byte(value)); err != nil {
			t.Fatalf("valid address %q: %v", value, err)
		}
	}
}

func TestWifiExistingUnicastAddressIsPreservedWithoutFactoryOrRandomAccess(t *testing.T) {
	ops := wifiAddressOperations{
		current: func() ([]byte, error) { return []byte("00:12:34:56:78:90"), nil },
		factory: func() ([]byte, error) { t.Fatal("read factory despite valid current address"); return nil, nil },
		local:   func() (net.HardwareAddr, error) { t.Fatal("generated replacement"); return nil, nil },
		apply:   func(net.HardwareAddr) error { t.Fatal("changed valid current address"); return nil },
	}
	result, err := prepareWifiAddress(ops)
	if err != nil || result.Applied || result.FactoryAddressVerified || result.Source != "existing-valid-interface-address" {
		t.Fatalf("%+v %v", result, err)
	}
}

func TestWifiRestoresMeasuredFactoryAddressAndVerifiesBeforeSupplicant(t *testing.T) {
	current, applied := "00:00:00:00:00:00", 0
	ops := wifiAddressOperations{
		current: func() ([]byte, error) { return []byte(current), nil },
		factory: func() ([]byte, error) { return []byte("00:12:34:56:78:90\n"), nil },
		local:   func() (net.HardwareAddr, error) { t.Fatal("ignored valid OEM address"); return nil, nil },
		apply:   func(value net.HardwareAddr) error { applied++; current = value.String(); return nil },
	}
	result, err := prepareWifiAddress(ops)
	if err != nil || !result.Applied || !result.FactoryAddressVerified || result.OEMPartitionsWritten || applied != 1 {
		t.Fatalf("%+v %v applied=%d", result, err, applied)
	}
	current = "00:00:00:00:00:00"
	ops.apply = func(net.HardwareAddr) error { return nil }
	if _, err := prepareWifiAddress(ops); err == nil {
		t.Fatal("accepted failed address readback")
	}
	ops.apply = func(net.HardwareAddr) error { return errors.New("driver rejected address") }
	if _, err := prepareWifiAddress(ops); err == nil {
		t.Fatal("ignored driver failure")
	}
}

func TestWifiInvalidOEMUsesOnlyExplicitLocalFallback(t *testing.T) {
	for _, factory := range []string{"", "00:00:00:00:00:00", "01:23:45:67:89:ab"} {
		current := "00:00:00:00:00:00"
		ops := wifiAddressOperations{
			current: func() ([]byte, error) { return []byte(current), nil },
			factory: func() ([]byte, error) { return []byte(factory), nil },
			local:   func() (net.HardwareAddr, error) { return net.ParseMAC("02:12:34:56:78:90") },
			apply:   func(address net.HardwareAddr) error { current = address.String(); return nil },
		}
		result, err := prepareWifiAddress(ops)
		if err != nil || result.FactoryAddressVerified || result.Source != "persistent-locally-administered-fallback" {
			t.Fatalf("%+v %v", result, err)
		}
	}
}

func TestLocalWifiAddressPersistsWithCorrectBitsAndRejectsLinksOrCorruption(t *testing.T) {
	dir := t.TempDir()
	if err := os.Chmod(dir, 0700); err != nil {
		t.Fatal(err)
	}
	path := filepath.Join(dir, "wifi-mac")
	calls := 0
	random := func(ctx context.Context, out []byte) error {
		calls++
		for i := range out {
			out[i] = byte(i)
		}
		out[0] = 0xff
		return nil
	}
	first, err := localWifiAddress(context.Background(), path, random)
	if err != nil || first.String() != "fe:01:02:03:04:05" {
		t.Fatalf("%s %v", first, err)
	}
	second, err := localWifiAddress(context.Background(), path, random)
	if err != nil || second.String() != first.String() || calls != 1 {
		t.Fatalf("%s %v random calls=%d", second, err, calls)
	}
	for _, value := range []string{"bad", "00:12:34:56:78:90", "00:00:00:00:00:00"} {
		if err := os.WriteFile(path, []byte(value), 0600); err != nil {
			t.Fatal(err)
		}
		if _, err := localWifiAddress(context.Background(), path, random); err == nil {
			t.Fatal("replaced invalid existing identity")
		}
		data, _ := os.ReadFile(path)
		if string(data) != value {
			t.Fatal("modified existing identity")
		}
	}
	if err := os.Remove(path); err != nil {
		t.Fatal(err)
	}
	outside := filepath.Join(dir, "outside")
	if err := os.WriteFile(outside, []byte("02:12:34:56:78:90\n"), 0600); err != nil {
		t.Fatal(err)
	}
	if err := os.Symlink(outside, path); err != nil {
		t.Fatal(err)
	}
	if _, err := localWifiAddress(context.Background(), path, random); err == nil {
		t.Fatal("followed saved MAC symlink")
	}
	if calls != 1 {
		t.Fatal("replaced corrupt or linked identity using new randomness")
	}
}

func TestLocalWifiAddressCancellationDoesNotCreatePersistentState(t *testing.T) {
	ctx, cancel := context.WithCancel(context.Background())
	cancel()
	path := filepath.Join(t.TempDir(), "wifi-mac")
	_, err := localWifiAddress(ctx, path, func(context.Context, []byte) error { t.Fatal("generated after cancellation"); return nil })
	if !errors.Is(err, context.Canceled) {
		t.Fatal(err)
	}
	if _, err := os.Lstat(path); !errors.Is(err, os.ErrNotExist) {
		t.Fatal("created identity after cancellation")
	}
}

func TestWifiLocalAddressPrefersSameDeviceFactoryAddress(t *testing.T) {
	current := "02:12:34:56:78:90"
	ops := wifiAddressOperations{
		current: func() ([]byte, error) { return []byte(current), nil },
		factory: func() ([]byte, error) { return []byte("00:12:34:56:78:91\n"), nil },
		local:   func() (net.HardwareAddr, error) { t.Fatal("unexpected fallback"); return nil, nil },
		apply:   func(a net.HardwareAddr) error { current = a.String(); return nil },
	}
	got, err := prepareWifiAddress(ops)
	if err != nil || !got.Applied || !got.FactoryAddressVerified || current != "00:12:34:56:78:91" {
		t.Fatalf("%+v %v", got, err)
	}
}

func TestWifiControlOnlyMarker(t *testing.T) {
	path := filepath.Join(t.TempDir(), "wifi-control-only")
	check := func(want, bad bool) {
		t.Helper()
		got, err := wifiControlOnly(path)
		if got != want || (err != nil) != bad {
			t.Fatalf("got %v, %v; expected %v, bad=%v", got, err, want, bad)
		}
	}
	check(false, false)
	if err := os.WriteFile(path, nil, 0600); err != nil {
		t.Fatal(err)
	}
	check(true, false)
	if err := os.WriteFile(path, []byte("invalid"), 0600); err != nil {
		t.Fatal(err)
	}
	check(false, true)
	if err := os.WriteFile(path, nil, 0600); err != nil {
		t.Fatal(err)
	}
	if err := os.Chmod(path, 0644); err != nil {
		t.Fatal(err)
	}
	check(false, true)
	if err := os.Remove(path); err != nil {
		t.Fatal(err)
	}
	if err := os.Symlink(filepath.Join(filepath.Dir(path), "missing"), path); err != nil {
		t.Fatal(err)
	}
	check(false, true)
}
