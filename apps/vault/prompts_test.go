// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package main

import (
	"context"
	"encoding/binary"
	"fmt"
	"io"
	"os"
	"strings"
	"syscall"
	"testing"
	"time"
)

// Exercise the panel and the real USB request loop with fresh challenges and
// channel IDs. The disposable store is independent of the device's Vault.
func TestPausedRetryUSB(t *testing.T) {
	s := store{t.TempDir()}
	check(t, s.setup([]byte(testPIN)))
	pair, err := syscall.Socketpair(syscall.AF_UNIX, syscall.SOCK_STREAM, 0)
	check(t, err)
	for _, fd := range pair {
		check(t, syscall.SetNonblock(fd, true))
	}
	host, dev := os.NewFile(uintptr(pair[0]), "host"), os.NewFile(uintptr(pair[1]), "device")
	defer host.Close()
	p := panel{width: 1024, height: 600, opened: true}
	p.notify("READY")
	input := make(chan []byte, 1)
	events := make(chan string, 8)
	p.ui.notify = func(text string) { events <- text }
	ctx, cancel := context.WithTimeout(context.Background(), 90*time.Second)
	finished := make(chan struct{})
	go func() {
		defer close(finished)
		serve(ctx, s, dev, input, func() bool { return true }, &p.ui)
	}()
	defer func() { cancel(); <-finished }()
	next := func(want page) {
		t.Helper()
		select {
		case line := <-events:
			p.notify(line)
			if p.page != want {
				t.Fatalf("unexpected page %v, want %v", p.page, want)
			}
		case <-time.After(5 * time.Second):
			t.Fatal("missing panel event")
		}
	}
	read := func() report {
		t.Helper()
		check(t, host.SetReadDeadline(time.Now().Add(4*time.Second)))
		var r report
		_, err := io.ReadFull(host, r[:])
		check(t, err)
		return r
	}
	initChannel := func() uint32 {
		check(t, send(host, message{broadcast, initHID, random(8)}))
		r := read()
		if r[4] != initHID {
			t.Fatal("missing channel")
		}
		return binary.BigEndian.Uint32(r[15:19])
	}
	id := initChannel()
	sign := func(site string) {
		check(t, send(host, message{id, cborHID, append([]byte{2}, marshal(t, fields{1: site, 2: random(32)})...)}))
	}
	reply := func(status byte) {
		t.Helper()
		for {
			r := read()
			if r[4] == keepAlive {
				if len(events) != 0 && status == 0x27 {
					t.Fatal("automatic retry prompted for a PIN")
				}
				continue
			}
			if r[4] != cborHID || binary.BigEndian.Uint16(r[5:]) != 1 || r[7] != status {
				t.Fatalf("expected status %x, got %x", status, r[7])
			}
			return
		}
	}
	sign("example.org")
	next(verify)
	enter(&p, "123")
	input <- p.press(12, time.Now())
	next(status)
	reply(0x27)
	paused := p.ui.paused.Load()
	if paused == nil || !strings.Contains(p.frame(), "Resume") || p.used != 0 {
		t.Fatal("cancellation did not pause")
	}
	for range 3 {
		id = initChannel()
		sign("example.org")
		reply(0x27)
	}
	// Browser fallback requests must not reopen the PIN page either.
	makeCred := fields{1: random(32), 2: attrs{"id": "example.org"}, 3: attrs{"id": []byte("other")}, 4: []params{{"public-key", -7}}}
	check(t, send(host, message{id, cborHID, append([]byte{1}, marshal(t, makeCred)...)}))
	reply(0x27)
	if len(events) != 0 || p.ui.paused.Load() != paused {
		t.Fatal("automatic retry interrupted the panel or extended the timer")
	}
	sign("other.example")
	next(verify)
	check(t, send(host, message{id, cancelHID, nil}))
	next(status)
	reply(0x2d)
	if p.ui.paused.Load() != paused {
		t.Fatal("an unrelated request cleared the pause")
	}
	b := p.button(17)
	for _, kind := range []string{"DOWN", "UP"} {
		if msg := p.input(fmt.Sprintf("%s %d %d %d", kind, p.epoch, b.x+3, b.y+3), time.Now()); msg != nil {
			t.Fatal("resume should never approve a request")
		}
	}
	sign("example.org")
	next(verify)
	if p.used != 0 || p.ui.paused.Load() != nil {
		t.Fatal("expected a fresh prompt")
	}
	enter(&p, testPIN)
	now := time.Now()
	p.press(11, now)
	input <- p.press(13, now.Add(time.Second))
	reply(0x2e)
	next(status)
	if !strings.Contains(p.frame(), "No matching passkey") {
		t.Fatal("missing failure explanation")
	}
	sign("example.org")
	reply(0x27)
	if len(events) != 0 {
		t.Fatal("new PIN prompt after terminal error")
	}
}

func TestPausedRetryPanel(t *testing.T) {
	now := time.Now()
	for _, request := range []string{"SIGN example.org", "CREATE example.org", "CHOOSE example.org One\x00Two"} {
		p := panel{width: 320, height: 320, opened: true, swipe: true}
		p.notify("ASK abcdef0123456789 " + request)
		if p.page == verify {
			enter(&p, testPIN)
			p.press(11, now)
		}
		if string(p.input(fmt.Sprintf("BACK %d", p.epoch), now)) != "CANCEL abcdef0123456789" {
			t.Fatal("missing cancel")
		}
		p.notify("READY")
		if !p.ui.blocked("example.org", now) || p.ui.blocked("unrelated.example", now) ||
			p.accounts != nil || p.digits != [12]byte{} || strings.Contains(p.frame(), "Enter PIN") {
			t.Fatal("cancel did not isolate the site and clear the prompt")
		}
		if p.ui.blocked("example.org", now.Add(time.Minute)) {
			t.Fatal("pause did not expire")
		}
	}
	for _, code := range []byte{0x19, 0x28, 0x2e} {
		var ui promptUI
		ui.failed("example.org", code, now)
		if !ui.blocked("example.org", now) || ui.blocked("elsewhere.org", now) {
			t.Fatalf("failed status %x", code)
		}
	}
	var ui promptUI
	for _, code := range []byte{0, 0x27, 0x2d} {
		ui.failed("example.org", code, now)
	}
	if ui.blocked("example.org", now) {
		t.Fatal("unexpected pause")
	}
}
