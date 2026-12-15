// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package main

import (
	"bytes"
	"encoding/binary"
	"fmt"
	"os"
	"strings"
	"syscall"
	"testing"
	"time"
)

func enter(p *panel, digits string) {
	for _, n := range digits {
		p.press(strings.IndexRune(numbers, n), time.Time{})
	}
}

func TestJ13USBErrorFitsOnePanelLine(t *testing.T) {
	if reason := usbFailure("j13_fido: No such device"); reason != "j13_fido: No such device" {
		t.Fatal(reason)
	}
	for _, reason := range []string{"", "driver\nE", "driver\x00", strings.Repeat("x", 81)} {
		if usbFailure(reason) != "USB driver unavailable" {
			t.Fatal(reason)
		}
	}
}

func TestJ13VaultOnlyAcceptsPrivateInternalData(t *testing.T) {
	for _, good := range []string{"/dev/actd", "/dev/block/actd"} {
		if !j13PrivateMount(good + " /mnt/private ext4 rw,nosuid,nodev,noexec 0 0\n") {
			t.Fatal(good)
		}
	}
	for _, bad := range []string{"/dev/mmcblk1p1 /mnt/private ext4 rw", "/dev/actd /storage/Device ext4 rw",
		"tmpfs /mnt/private tmpfs rw", "/dev/actd /mnt/private ext4 ro,noexec", "/dev/actb /mnt/private vfat rw"} {
		if j13PrivateMount(bad) {
			t.Fatal(bad)
		}
	}
}

func TestTabletGestureNavigation(t *testing.T) {
	p := panel{width: 1024, height: 600}
	now := time.Unix(123, 0)
	p.input("NAV swipe", now)
	back := func(id uint64) []byte { return p.input(fmt.Sprintf("BACK %d", id), now) }
	p.notify("SETUP")
	back(p.epoch)
	if p.page != create {
		t.Fatal("setup dismissed")
	}
	p.notify("READY")
	p.input("OPEN", now)
	if strings.Contains(p.frame(), "Back") || p.hit(512, 567) != -1 {
		t.Fatal("Back button still active")
	}
	old := p.epoch
	p.notify("ASK abcdef0123456789 SIGN localhost")
	enter(&p, testPIN)
	p.press(11, now)
	if back(old) != nil || p.page != confirm {
		t.Fatal("stale gesture affected a request")
	}
	if string(back(p.epoch)) != "CANCEL abcdef0123456789" || p.digits != [12]byte{} {
		t.Fatal("back must cancel, never approve")
	}
	p.notify("READY")
	back(p.epoch)
	if p.frame() != "H\n" {
		t.Fatal("failed to dismiss")
	}
	p.notify("ERROR")
	back(p.epoch)
	if p.frame() != "H\n" {
		t.Fatal("error trapped the user")
	}
}

func TestNativeSetupAndPresence(t *testing.T) {
	p := panel{width: 640, height: 480}
	p.notify("SETUP")
	p.press(12, time.Time{})
	if p.page != create {
		t.Fatal("setup dismissed")
	}
	enter(&p, testPIN)
	if p.press(11, time.Time{}) != nil || p.page != repeat {
		t.Fatal("PIN not confirmed")
	}
	enter(&p, "112233")
	if p.press(11, time.Time{}) != nil || p.page != create {
		t.Fatal("wrong PIN accepted")
	}
	enter(&p, testPIN)
	p.press(11, time.Time{})
	enter(&p, testPIN)
	if got := p.press(11, time.Time{}); string(got) != "SET "+testPIN {
		t.Fatal("failed enrollment")
	}
	p.notify("READY")
	if p.frame() != "H\n" {
		t.Fatal("setup stayed open")
	}
	now := time.Unix(42, 0)
	p.input("OPEN", now)
	if !strings.Contains(p.frame(), "Back") {
		t.Fatal("tile did not open")
	}
	for _, action := range []string{"CREATE localhost", "SIGN localhost", "HMAC USB"} {
		p.notify("ASK abcdef0123456789 " + action)
		enter(&p, testPIN)
		old := p.epoch
		if p.press(11, now) != nil || p.page != confirm {
			t.Fatal("PIN alone authorized request")
		}
		frame := p.frame()
		if strings.Contains(frame, testPIN) || strings.Contains(frame, p.tag) || !strings.Contains(frame, "Touch to approve") {
			t.Fatal("invalid approval screen")
		}
		send := func(kind string, id uint64, when time.Time) []byte {
			return p.input(fmt.Sprintf("%s %d 320 260", kind, id), when)
		}
		later := now.Add(time.Second)
		send("DOWN", p.epoch, now)
		if send("UP", p.epoch, later) != nil {
			t.Fatal("early touch")
		}
		send("DOWN", old, later)
		if send("UP", p.epoch, later) != nil {
			t.Fatal("old touch")
		}
		send("DOWN", p.epoch, later)
		if got := send("UP", p.epoch, later); string(got) != "PIN abcdef0123456789 "+testPIN {
			t.Fatal("missing approval")
		}
		if p.digits != [12]byte{} || p.first != [12]byte{} || p.tag != "" || p.press(13, later) != nil {
			t.Fatal("approval could be repeated")
		}
		p.notify("READY")
		if p.page != status {
			t.Fatal("did not return to app")
		}
	}
}

func TestPhysicalButtonAndCancel(t *testing.T) {
	p := panel{width: 640, height: 480, pad: true}
	now := time.Now()
	p.notify("ASK 0123456789abcdef SIGN example.org")
	enter(&p, testPIN)
	p.press(11, now)
	key := fmt.Sprintf("KEY %d 304", p.epoch)
	if p.input(key, now) != nil || p.input(fmt.Sprintf("KEY %d 305", p.epoch), now) == nil {
		t.Fatal("early press or cancel failed")
	}
	p.notify("ASK 0011223344556677 HMAC USB")
	enter(&p, testPIN)
	p.press(11, now)
	now = now.Add(time.Second)
	if p.input(key, now) != nil {
		t.Fatal("prior request approved new challenge")
	}
	if b := p.input(fmt.Sprintf("KEY %d 304", p.epoch), now); string(b) != "PIN 0011223344556677 "+testPIN {
		t.Fatal("new button press was not accepted")
	}
	p.notify("ASK 0011223344556677 SIGN invalid/host")
	if p.page != unavailable {
		t.Fatal("invalid site accepted")
	}
}

func TestJ13PacketEpochAndLocalSelection(t *testing.T) {
	root := t.TempDir() + "/"
	write := func(name string, b []byte) { t.Helper(); check(t, os.WriteFile(root+name, b, 0600)) }
	write("attachment", []byte("6985\n"))
	check(t, askMode(root, "vault"))
	if state(root+"mode-request") != "6985 vault" {
		t.Fatal("incorrect local mode request")
	}
	if askMode(root, "debug") == nil {
		t.Fatal("Vault should not request debug")
	}
	write("session", binary.LittleEndian.AppendUint32(nil, 7))
	write("packet", nil)
	p := &j13Port{root: root, epoch: 7, closed: make(chan struct{})}
	if !p.attached() {
		t.Fatal("epoch mismatch")
	}
	r := random(64)
	n, err := p.Write(r)
	if err != nil || n != 64 {
		t.Fatal("write", err)
	}
	out := make([]byte, 64)
	n, err = p.Read(out)
	if err != nil || n != 64 || !bytes.Equal(r, out) {
		t.Fatal("round trip", err)
	}
	p.epoch++
	if _, err = p.Read(out); err == nil || p.attached() {
		t.Fatal("stale epoch")
	}
	if _, err = p.Write(r[:63]); err == nil {
		t.Fatal("short write")
	}
}

// An unavailable IN request used to make File.Write wait for a readiness
// event before Vault could even check its deadline. A full, unread FIFO
// models a pollable packet file which keeps returning EAGAIN.
func TestJ13BusyWriteRespectsDeadline(t *testing.T) {
	root := t.TempDir() + "/"
	path := root + "packet"
	check(t, syscall.Mkfifo(path, 0600))
	fd, err := syscall.Open(path, syscall.O_RDWR|syscall.O_NONBLOCK, 0)
	check(t, err)
	defer syscall.Close(fd)
	var data [68]byte
	for {
		if _, err = syscall.Write(fd, data[:]); err == syscall.EAGAIN {
			break
		}
		check(t, err)
	}
	p := &j13Port{root: root, epoch: 1, closed: make(chan struct{})}
	check(t, p.SetWriteDeadline(time.Now().Add(25*time.Millisecond)))
	result := make(chan error, 1)
	go func() {
		_, err := p.Write(data[4:])
		result <- err
	}()
	select {
	case err := <-result:
		if err != os.ErrDeadlineExceeded {
			t.Fatalf("busy write returned %v", err)
		}
	case <-time.After(time.Second):
		t.Fatal("busy packet file blocked the next USB request")
	}
}

func TestJ13FeatureReply(t *testing.T) {
	root := t.TempDir() + "/"
	p := &j13Port{root: root, epoch: 7}
	for _, success := range []bool{false, true} {
		check(t, os.WriteFile(root+"packet", nil, 0600))
		s := slot{waiting: true}
		mac := random(20)
		if success {
			s.complete(mac)
		}
		check(t, p.respond(23, &s))
		data, err := os.ReadFile(root + "packet")
		check(t, err)
		if len(data) < 8 || binary.LittleEndian.Uint32(data) != 7 || binary.LittleEndian.Uint32(data[4:]) != 23 {
			t.Fatal("wrong session or round")
		}
		if !success {
			if len(data) != 8 {
				t.Fatal("unexpected payload on rejection")
			}
			continue
		}
		if len(data) != 48 || s.reply != nil || !bytes.Equal(data[40:], []byte{0, 0, 0, 0, 0, 0, 0, 0x40}) {
			t.Fatal("missing terminator")
		}
		var payload []byte
		for i := 0; i < 4; i++ {
			part := data[8+i*8 : 16+i*8]
			if part[7] != 0x40+byte(i) {
				t.Fatal("bad feature sequence")
			}
			payload = append(payload, part[:7]...)
		}
		if !bytes.Equal(payload[:20], mac) || binary.LittleEndian.Uint16(payload[20:]) != ^crc(mac) {
			t.Fatal("bad feature response")
		}
	}
}
