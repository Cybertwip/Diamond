// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package main

import (
	"bytes"
	"context"
	"encoding/binary"
	"io"
	"os"
	"os/exec"
	"strings"
	"sync/atomic"
	"syscall"
	"testing"
	"time"
)

func TestLibfido2(t *testing.T) {
	host := os.Getenv("VAULT_TEST_HOST")
	if host == "" {
		t.Skip("set VAULT_TEST_HOST to the compiled tests/host.c")
	}
	s := store{t.TempDir()}
	check(t, s.setup([]byte(testPIN)))
	pair, e := syscall.Socketpair(syscall.AF_UNIX, syscall.SOCK_SEQPACKET, 0)
	if e != nil {
		pair, e = syscall.Socketpair(syscall.AF_UNIX, syscall.SOCK_STREAM, 0)
	}
	check(t, e)
	client := os.NewFile(uintptr(pair[0]), "client")
	defer client.Close()
	check(t, syscall.SetNonblock(pair[1], true))
	device := os.NewFile(uintptr(pair[1]), "device")
	ctx, cancel := context.WithTimeout(context.Background(), 20*time.Second)
	defer cancel()
	input := make(chan []byte, 1)
	var approvals, picks atomic.Int32
	finished := make(chan struct{})
	go func() {
		defer close(finished)
		serve(ctx, s, device, input, func() bool { return true }, &promptUI{notify: func(line string) {
			p := panel{width: 1024, height: 600}
			p.notify(line)
			now := time.Now().Add(time.Second)
			switch p.page {
			case verify:
				if p.site != "localhost" {
					t.Error("wrong site")
					cancel()
					return
				}
				approvals.Add(1)
				enter(&p, testPIN)
				p.press(11, now)
				input <- p.press(13, now.Add(time.Second))
			case choose:
				if picks.Add(1) == 1 {
					p.press(15, now) // Older account, then newest.
				}
				input <- p.press(13, now.Add(time.Second))
			}
		}})
	}()
	cmd := exec.CommandContext(ctx, host)
	cmd.Stdin = client
	cmd.Stdout = client
	cmd.Stderr = os.Stderr
	e = cmd.Run()
	client.Close()
	cancel()
	<-finished
	check(t, e)
	if approvals.Load() != 4 || picks.Load() != 2 {
		t.Fatal("expected four local approvals and two account choices")
	}
}

func TestOTPSlot(t *testing.T) {
	var s slot
	now := time.Now()
	if crc([]byte("123456789")) != 0x6f91 {
		t.Fatal("wrong CRC convention")
	}
	for _, in := range [][]byte{[]byte("Hi There"), {1, 2, 3, 0}, bytes.Repeat([]byte{'x'}, 64)} {
		var frame [70]byte
		if in[len(in)-1] == 0 {
			copy(frame[:], bytes.Repeat([]byte{1}, 64))
		}
		copy(frame[:], in)
		frame[64] = 0x38
		binary.LittleEndian.PutUint16(frame[65:], crc(frame[:64]))
		var challenge []byte
		for n := 0; n < 10; n++ {
			var p feature
			copy(p[:7], frame[n*7:])
			if p == (feature{}) && n != 0 && n != 9 {
				continue
			}
			p[7] = 0x80 | byte(n)
			challenge = s.set(p, now)
		}
		if !bytes.Equal(in, challenge) || s.get()[7] != 0x20 {
			t.Fatal("slot challenge")
		}
		digest, e := legacyMAC(bytes.Repeat([]byte{11}, 20), challenge)
		check(t, e)
		s.complete(digest)
		var result []byte
		for i := 0; i < 4; i++ {
			p := s.get()
			if p[7] != 0x40|byte(i) {
				t.Fatal("packet sequence")
			}
			result = append(result, p[:7]...)
		}
		if !bytes.Equal(result[:20], digest) || crc(result[:22]) != 0xf0b8 || s.get()[7] != 0x40 || s.get()[7] != 0 {
			t.Fatal("OTP response")
		}
	}
	s.set(feature{7: 0x80}, now)
	if s.set(feature{1: 0x38, 7: 0x89}, now) != nil {
		t.Fatal("bad CRC")
	}
}

func TestCancelDuringApproval(t *testing.T) {
	s := store{t.TempDir()}
	check(t, s.setup([]byte(testPIN)))
	pair, e := syscall.Socketpair(syscall.AF_UNIX, syscall.SOCK_STREAM, 0)
	check(t, e)
	for _, fd := range pair {
		check(t, syscall.SetNonblock(fd, true))
	}
	host, dev := os.NewFile(uintptr(pair[0]), "host"), os.NewFile(uintptr(pair[1]), "device")
	defer host.Close()
	check(t, host.SetDeadline(time.Now().Add(4*time.Second)))
	events := make(chan string, 8)
	ctx, stop := context.WithCancel(context.Background())
	finished := make(chan struct{})
	go func() {
		defer close(finished)
		serve(ctx, s, dev, nil, func() bool { return true }, &promptUI{notify: func(line string) { events <- line }})
	}()
	defer func() { stop(); <-finished }()
	read := func() report {
		var r report
		_, e := io.ReadFull(host, r[:])
		check(t, e)
		return r
	}
	check(t, send(host, message{broadcast, initHID, random(8)}))
	r := read()
	id := binary.BigEndian.Uint32(r[15:19])
	req := fields{1: random(32), 2: attrs{"id": "localhost"}, 3: attrs{"id": []byte("account")}, 4: []params{{"public-key", -7}}}
	check(t, send(host, message{id, cborHID, append([]byte{1}, marshal(t, req)...)}))
	if p := read(); p[4] != keepAlive || p[7] != 2 {
		t.Fatal("expected local presence")
	}
	check(t, send(host, message{id, cancelHID, nil}))
	for {
		p := read()
		if p[4] == keepAlive {
			continue
		}
		if p[4] != cborHID || p[7] != 0x2d {
			t.Fatal("expected cancel")
		}
		break
	}
	if !strings.HasSuffix(<-events, " CREATE localhost") || <-events != "READY" {
		t.Fatal("prompt not cleared")
	}
	u, e := s.unlock([]byte(testPIN))
	check(t, e)
	if len(u.Keys) != 0 {
		t.Fatal("canceled registration persisted")
	}
}
