// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package main

import (
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"
)

func testHosts(t *testing.T) debugHosts {
	t.Helper()
	dirs := []string{t.TempDir(), t.TempDir()}
	for _, dir := range dirs {
		if err := os.Chmod(dir, 0700); err != nil {
			t.Fatal(err)
		}
	}
	return debugHosts{filepath.Join(dirs[0], "paired-hosts"), filepath.Join(dirs[1], "paired-hosts")}
}

func TestDebugPairingPersistsAndRevokeInvalidatesApprovals(t *testing.T) {
	h := testHosts(t)
	first, second := strings.Repeat("a", 32), strings.Repeat("b", 32)
	for _, key := range []string{first, second} {
		guard, err := openHosts(h.temporary)
		if err != nil {
			t.Fatal(err)
		}
		if err = h.approve(guard, key, "Laptop"); err != nil {
			t.Fatal(err)
		}
		guard.Close()
	}
	rebooted := debugHosts{h.store, testHosts(t).temporary}
	if !rebooted.known(first) || !rebooted.known(second) {
		t.Fatal("did not remember both computers")
	}
	if err := rebooted.forget(first); err != nil || rebooted.known(first) || !rebooted.known(second) {
		t.Fatal("unpair changed other hosts", err)
	}
	session := debugSession{hosts: rebooted, proved: second, read: func(string) string { return "live" }}
	session.expires = time.Now().Add(time.Minute)
	if _, ok := session.reply("status"); !ok {
		t.Fatal("expected paired host")
	}
	guard, err := openHosts(rebooted.temporary)
	if err != nil {
		t.Fatal(err)
	}
	defer guard.Close()
	// The dashboard deletes the keys and retires the prompt directory.
	if err = os.Remove(rebooted.record(second)); err != nil {
		t.Fatal(err)
	}
	if err = os.Remove(rebooted.temporary); err != nil {
		t.Fatal(err)
	}
	if _, ok := session.reply("status"); ok {
		t.Fatal("cached trust survived revocation")
	}
	if err = os.Mkdir(rebooted.temporary, 0700); err != nil {
		t.Fatal(err)
	}
	if rebooted.approve(guard, first, "Laptop") == nil || h.known(first) {
		t.Fatal("stale approval recreated trust")
	}
}

func TestPairingRejectsRedirectedOrSharedRecords(t *testing.T) {
	h := testHosts(t)
	key := strings.Repeat("a", 32)
	guard, err := openHosts(h.temporary)
	if err != nil {
		t.Fatal(err)
	}
	defer guard.Close()
	if err = os.Symlink(h.temporary, h.store); err != nil {
		t.Fatal(err)
	}
	if h.approve(guard, key, "test") == nil {
		t.Fatal("trusted redirected store")
	}
	if err = os.Remove(h.store); err != nil {
		t.Fatal(err)
	}
	if err = h.approve(guard, key, "test"); err != nil {
		t.Fatal(err)
	}
	if err = os.Chmod(h.record(key), 0644); err != nil {
		t.Fatal(err)
	}
	if h.known(key) {
		t.Fatal("trusted shared key record")
	}
	if err = os.Remove(h.record(key)); err != nil {
		t.Fatal(err)
	}
	if err = os.Symlink("/dev/null", h.record(key)); err != nil {
		t.Fatal(err)
	}
	if h.known(key) || h.approve(guard, key, "test") == nil {
		t.Fatal("followed symlink")
	}
}
