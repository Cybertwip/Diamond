// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package main

import (
	"bytes"
	"context"
	"encoding/binary"
	"fmt"
	"io"
	"os"
	"path/filepath"
	"strconv"
	"strings"
	"syscall"
	"time"
)

func state(path string) string { b, _ := os.ReadFile(path); return strings.TrimSpace(string(b)) }
func diskMount(path string) bool {
	for _, line := range strings.Split(state("/proc/mounts"), "\n") {
		parts := strings.Fields(line)
		if len(parts) > 2 && parts[1] == path && parts[2] == "ext4" && strings.HasPrefix(parts[0], "/dev/") {
			return true
		}
	}
	return false
}

func j13PrivateMount(mounts string) bool {
	for _, line := range strings.Split(mounts, "\n") {
		p := strings.Fields(line)
		if len(p) >= 4 && p[1] == "/mnt/private" {
			return (p[0] == "/dev/actd" || p[0] == "/dev/block/actd") && p[2] == "ext4" &&
				strings.Contains(","+p[3]+",", ",rw,")
		}
	}
	return false
}

func dataRoot() (string, bool) {
	if joinet() {
		if state("/run/diamond-j13-vault-storage") == "actd" && j13PrivateMount(state("/proc/mounts")) {
			return "/mnt/private", true
		}
		// Never enroll a new, temporary key in place of a missing vault.
		return "", false
	}
	switch state("/run/diamond-preferences-ready") {
	case "1":
		if diskMount("/run/diamond-userdata") {
			return "/run/diamond-userdata", true
		}
		return "/run", false
	case "emmc":
		if diskMount("/run/diamond-data/system") && strings.Contains(state("/run/diamond-data/status.json"), `"persistent":true`) {
			return "/run/diamond-data/system", true
		}
		return "", false
	case "ram":
		return "/run", false
	}
	return "", false
}
func openStore(base string) (store, *os.File, error) {
	s := store{filepath.Join(base, ".diamond-vault")}
	if path, e := filepath.EvalSymlinks(base); e != nil || path != base {
		return s, nil, storage
	}
	if e := os.Mkdir(s.dir, 0700); e != nil && !os.IsExist(e) {
		return s, nil, storage
	}
	fi, e := os.Lstat(s.dir)
	if e != nil || !fi.IsDir() || fi.Mode().Perm() != 0700 || fi.Sys().(*syscall.Stat_t).Uid != uint32(os.Geteuid()) {
		return s, nil, storage
	}
	dir, e := os.Open(s.dir)
	if e != nil {
		return s, nil, e
	}
	if syscall.Flock(int(dir.Fd()), syscall.LOCK_EX|syscall.LOCK_NB) != nil {
		dir.Close()
		return s, nil, storage
	}
	return s, dir, nil
}
func enroll(ctx context.Context, s store, persistent bool, input <-chan []byte, notify func(string)) bool {
	if raw, e := s.read("vault.bin"); e == nil {
		return len(raw) >= len(version)+44 && bytes.HasPrefix(raw, []byte(version))
	} else if !os.IsNotExist(e) {
		return false
	}
	if persistent {
		notify("SETUP")
	} else {
		notify("SESSION")
	}
	for {
		select {
		case <-ctx.Done():
			return false
		case line := <-input:
			pin, ok := bytes.CutPrefix(line, []byte("SET "))
			if !ok || !validPIN(pin) {
				clear(line)
				continue
			}
			e := s.setup(pin)
			clear(line)
			return e == nil
		}
	}
}

type reportPort interface {
	io.ReadWriteCloser
	SetWriteDeadline(time.Time) error
}

func send(f reportPort, m message) error {
	if m.cmd == 0 {
		return nil
	}
	if err := f.SetWriteDeadline(time.Now().Add(time.Second)); err != nil {
		return err
	}
	for _, r := range m.reports() {
		n, e := f.Write(r[:])
		if e != nil {
			return e
		}
		if n != 64 {
			return io.ErrShortWrite
		}
	}
	return nil
}
func serve(ctx context.Context, s store, f reportPort, input <-chan []byte, attached func() bool, ui *promptUI) {
	notify := ui.notify
	ctx, cancel := context.WithCancel(ctx)
	defer f.Close()
	defer cancel()
	frames := make(chan report, 1)
	go func() {
		defer cancel()
		for {
			var r report
			n, err := f.Read(r[:])
			if err != nil || n != 64 {
				return
			}
			select {
			case frames <- r:
			case <-ctx.Done():
				return
			}
		}
	}()
	tick := time.NewTicker(100 * time.Millisecond)
	defer tick.Stop()
	t := transport{}
	var stop context.CancelFunc
	var done chan message
	var canceled, resync, legacy, prompted bool
	var site string
	var otp slot
	var features <-chan featureEvent
	var round uint32
	bridge, isJ13 := f.(*j13Port)
	if isJ13 {
		features = bridge.features
	} else if _, err := os.Stat(gadget + otpLink); err == nil {
		features = featureQueue(ctx)
	}
	begin := func(m message) {
		legacy = m.cid == 0
		prompted = false
		site = ""
		var op context.Context
		op, stop = context.WithTimeout(ctx, 55*time.Second)
		canceled = false
		resync = false
		if t.auth == nil {
			t.auth = newAuth(s, nil)
		}
		t.auth.context = op
		prompt := func(request, reply string) ([]byte, bool) {
			prompted = true
			tag := fmt.Sprintf("%x", random(8))
			notify("ASK " + tag + " " + request)
			for {
				select {
				case <-op.Done():
					return nil, false
				case line := <-input:
					value, ok := bytes.CutPrefix(line, []byte(reply+" "+tag+" "))
					if ok {
						return value, op.Err() == nil
					}
					if bytes.Equal(line, []byte("CANCEL "+tag)) {
						return nil, false
					}
					clear(line)
				}
			}
		}
		t.auth.confirm = func(action, rp string) ([]byte, bool) {
			if action != "HMAC" {
				if ui.blocked(rp, time.Now()) {
					// Deny without unlocking, disclosing a credential match, or
					// dismissing another screen with a spurious READY event.
					return nil, false
				}
				site = rp
			}
			pin, ok := prompt(action+" "+rp, "PIN")
			return pin, ok && validPIN(pin)
		}
		t.auth.choose = func(rp string, names []string) (int, bool) {
			// This event stays in-process. Only the chosen index comes back.
			value, ok := prompt("CHOOSE "+rp+" "+strings.Join(names, "\x00"), "PICK")
			index, err := strconv.Atoi(string(value))
			return index, ok && err == nil
		}
		done = make(chan message, 1)
		go func(ch chan message) { ch <- t.invoke(m) }(done)
	}
	defer func() {
		if stop != nil {
			stop()
			<-done
			if prompted {
				notify("READY")
			}
		}
	}()
	for {
		select {
		case <-ctx.Done():
			return
		case event := <-features:
			if event.reply != nil {
				event.reply <- otp.get()
				continue
			}
			if event.packet[7] == 0x8f && legacy && done != nil {
				stop()
				canceled = true
			}
			if challenge := otp.set(event.packet, time.Now()); challenge != nil {
				if done != nil || t.rx.cmd != 0 {
					otp = slot{}
					if isJ13 {
						_ = bridge.respond(event.round, &otp)
					}
					continue
				}
				round = event.round
				begin(message{0, slotHMAC, challenge})
			} else if isJ13 && event.packet[7] == 0x89 && !otp.waiting {
				_ = bridge.respond(event.round, &slot{})
			}
		case now := <-tick.C:
			if !attached() {
				return
			}
			if done != nil {
				if !legacy && !canceled && send(f, message{t.cid, keepAlive, []byte{2}}) != nil {
					return
				}
			} else if t.rx.cmd != 0 && now.After(t.rx.expires) {
				if send(f, failure(t.rx.cid, 5)) != nil {
					return
				}
				t.rx = assembly{}
			}
		case m := <-done:
			stop()
			stop = nil
			done = nil
			if prompted {
				if !canceled && m.cmd == cborHID && len(m.data) == 1 {
					ui.failed(site, m.data[0], time.Now())
				}
				notify("READY")
			}
			if canceled {
				m.data = []byte{0x2d}
				if m.cmd != cborHID {
					m = failure(m.cid, 0x7f)
				}
			}
			if legacy {
				if !canceled && attached() && m.cmd == slotHMAC {
					otp.complete(m.data)
				} else {
					otp = slot{}
				}
				if isJ13 && !canceled && attached() {
					if err := bridge.respond(round, &otp); err != nil {
						return
					}
				}
				legacy = false
				continue
			}
			if !resync && attached() && send(f, m) != nil {
				return
			}
		case r := <-frames:
			id := binary.BigEndian.Uint32(r[:])
			if done != nil {
				if !legacy && id == t.cid && r[4] == cancelHID && r[5] == 0 && r[6] == 0 {
					stop()
					canceled = true
					continue
				}
				if !legacy && id == t.cid && r[4] == initHID && binary.BigEndian.Uint16(r[5:]) == 8 {
					stop()
					canceled = true
					resync = true
				} else {
					if r[4]&0x80 != 0 && send(f, failure(id, 6)) != nil {
						return
					}
					continue
				}
			}
			m := t.receive(r, time.Now())
			if m.cmd == 0 {
				continue
			}
			if m.cmd != cborHID {
				if send(f, t.invoke(m)) != nil {
					return
				}
				continue
			}
			begin(m)
		}
	}
}
func run(ctx context.Context, s store, persistent bool, input <-chan []byte, ui *promptUI) {
	notify := ui.notify
	if s.dir == "" {
		notify("ERROR")
		return
	}
	if !enroll(ctx, s, persistent, input, notify) {
		notify("ERROR")
		return
	}
	notify("READY")
	if persistent && joinet() {
		j13USB(ctx, s, input, ui)
	} else if persistent {
		usb(ctx, s, input, ui)
	} else {
		<-ctx.Done()
	}
}

func main() {
	var err error = storage
	switch {
	case len(os.Args) == 3 && os.Args[1] == "--bind":
		err = bind(os.Args[2])
	case len(os.Args) == 2 && os.Args[1] == "--unbind":
		err = unbind()
	case len(os.Args) == 5 && os.Args[1] == "--panel":
		err = runPanel(os.Args[2:], os.Stdin, os.Stdout)
	}
	if err != nil {
		os.Exit(1)
	}
}
