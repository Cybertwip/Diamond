// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package main

import (
	"bytes"
	"crypto/ecdsa"
	"crypto/sha256"
	"fmt"
	"strings"
	"testing"
	"time"
	"unicode/utf8"
)

func TestAccountPair(t *testing.T) {
	v := fixture(t)
	first, pk1 := reg(t, v, random(32)) // Old format, no account label.
	second, pk2 := regUser(t, v, random(32), attrs{"id": []byte("second"), "name": "Second Test"})
	id1, id2 := first[55:87], second[55:87]
	v.auth = newAuth(v.auth.store, v.auth.confirm)
	sign := func(id []byte, user string, pk *ecdsa.PublicKey, choice int) {
		t.Helper()
		h := random(32)
		q := fields{1: "localhost", 2: h}
		if choice == -1 {
			q[3] = []desc{{"public-key", id}}
		}
		v.auth.choose = func(rp string, labels []string) (int, bool) {
			if choice < 0 || rp != "localhost" || len(labels) != 2 ||
				!strings.HasPrefix(labels[0], "Second Test [") || !strings.HasPrefix(labels[1], "Saved account [") {
				t.Fatal("unexpected account picker")
			}
			return choice, true
		}
		out := cmd(t, v, 2, q, 0)
		var credential desc
		var data, sig []byte
		var handle map[string][]byte
		check(t, decode.Unmarshal(out[1], &credential))
		check(t, decode.Unmarshal(out[2], &data))
		check(t, decode.Unmarshal(out[3], &sig))
		check(t, decode.Unmarshal(out[4], &handle))
		digest := sha256.Sum256(append(data, h...))
		if !bytes.Equal(credential.ID, id) || len(handle) != 1 || string(handle["id"]) != user ||
			!ecdsa.VerifyASN1(pk, digest[:], sig) || out[5] != nil || (out[6] != nil) != (choice >= 0) ||
			(choice >= 0 && !bytes.Equal(out[6], marshal(t, true))) {
			t.Fatal("assertion did not match the selected account")
		}
	}
	sign(id1, "account", pk1, 1)
	sign(id2, "second", pk2, 0)
	sign(id1, "account", pk1, -1)
	sign(id2, "second", pk2, -1)

	// Exercise the same PIN, review and deletion flow as the local panel.
	p := panel{width: 1024, height: 600, opened: true}
	p.notify("READY")
	var m management
	defer m.close()
	now := time.Now()
	p.press(16, now)
	enter(&p, testPIN)
	p.local(&m, v.auth.store, p.press(11, now))
	if p.page != browse || !strings.Contains(p.frame(), "Second Test") || !strings.Contains(p.frame(), "2 of 64 slots used") {
		t.Fatal("missing saved passkey")
	}
	now = time.Now().Add(time.Second)
	p.press(15, now)
	p.press(13, now.Add(time.Second))
	if p.page != remove || !strings.Contains(p.frame(), "Saved account") || !strings.Contains(p.frame(), "localhost") {
		t.Fatal("wrong confirmation")
	}
	msg := p.press(13, now.Add(3*time.Second))
	if string(msg) != "DELETE" {
		t.Fatal("missing deletion confirmation")
	}
	p.local(&m, v.auth.store, msg)
	if m.vault != nil || p.accounts != nil || p.page != status || !strings.Contains(p.frame(), "Passkey deleted") {
		t.Fatal("list stayed unlocked after deletion")
	}
	v.auth = newAuth(v.auth.store, v.auth.confirm)
	cmd(t, v, 2, fields{1: "localhost", 2: random(32), 3: []desc{{"public-key", id1}}}, 0x2e)
	sign(id2, "second", pk2, -2) // Sole remaining passkey, no picker.
}

func TestAccountLimits(t *testing.T) {
	v := fixture(t)
	first, _ := reg(t, v, random(32))
	q := fields{1: random(32), 2: attrs{"id": "localhost"}, 3: attrs{"id": []byte("account"), "name": "Changed name"}, 4: []params{{"public-key", -7}}, 7: attrs{"rk": true}}
	cmd(t, v, 1, q, 0x19)
	q[3] = attrs{"id": []byte("other")}
	q[5] = []desc{{"public-key", first[55:87]}}
	cmd(t, v, 1, q, 0x19)
	delete(q, 5)
	u, err := v.auth.store.unlock([]byte(testPIN))
	check(t, err)
	defer u.clearSecrets()
	for len(u.Keys) < maxKeys-1 {
		u.Keys = append(u.Keys, credential{RP: "elsewhere.test", ID: random(32), Resident: true, Name: "Other site"})
	}
	check(t, u.save(v.auth.store, false))
	cmd(t, v, 1, q, 0)
	q[3] = attrs{"id": []byte("last")}
	cmd(t, v, 1, q, 0x28)
	get := fields{1: "localhost", 2: random(32)}
	cmd(t, v, 2, get, 0x27) // Ambiguous, no screen available.
	v.auth.choose = func(_ string, names []string) (int, bool) {
		if len(names) != 2 {
			t.Fatal("another site was included")
		}
		return 0, false
	}
	cmd(t, v, 2, get, 0x27)
	v.auth.choose = func(string, []string) (int, bool) { return 2, true }
	cmd(t, v, 2, get, 0x27)
	get[3] = []desc{}
	cmd(t, v, 2, get, 0x2e)
}

func TestAccountPanel(t *testing.T) {
	name := accountName(" \x00\t", "猫\nE\n\x00\u202e"+strings.Repeat("é", 64))
	if len(name) > 64 || !utf8.ValidString(name) || !strings.HasPrefix(name, "猫 E é") ||
		strings.ContainsAny(name, "\x00\n\u202e") {
		t.Fatal("unsafe or truncated UTF-8 label")
	}
	p := panel{width: 320, height: 320, swipe: true}
	p.notify("ASK abcdef0123456789 CHOOSE localhost " + name + "\x00Earlier account")
	now := time.Now().Add(time.Second)
	tap := func(button int, epoch uint64, start, end time.Time) []byte {
		r := p.button(button)
		args := fmt.Sprintf(" %d %d %d", epoch, r.x+r.w/2, r.y+r.h/2)
		p.input("DOWN"+args, start)
		return p.input("UP"+args, end)
	}
	old := p.epoch
	tap(15, old, now, now)
	if p.selected != 1 || !strings.Contains(p.frame(), "Earlier account") || strings.Contains(p.frame(), p.tag) ||
		tap(13, old, now, now) != nil || tap(13, p.epoch, now, now.Add(time.Second)) != nil {
		t.Fatal("stale or held selection")
	}
	now = now.Add(time.Second)
	if string(tap(13, p.epoch, now, now)) != "PICK abcdef0123456789 1" || p.accounts != nil {
		t.Fatal("unexpected account choice")
	}
	p.notify("ASK abcdef0123456789 CHOOSE localhost One\x00Two")
	if string(p.input(fmt.Sprintf("BACK %d", p.epoch), now)) != "CANCEL abcdef0123456789" || p.accounts != nil {
		t.Fatal("swipe should cancel the picker")
	}
	for _, cancel := range []string{"back", "timeout", "request"} {
		p.show(browse)
		p.accounts = []account{{"example.org", "Private label"}}
		p.expires = now.Add(time.Minute)
		p.armed = now
		tap(13, p.epoch, now, now)
		if p.page != remove || tap(13, p.epoch, now, now.Add(2*time.Second)) != nil {
			t.Fatal("tap carried over to deletion")
		}
		id := p.epoch
		switch cancel {
		case "back":
			tap(12, id, now, now)
		case "timeout":
			p.expire(p.expires)
		case "request":
			p.notify("ASK abcdef0123456789 SIGN localhost")
		}
		if p.accounts != nil || strings.Contains(p.frame(), "Private label") ||
			tap(13, id, now.Add(2*time.Second), now.Add(2*time.Second)) != nil {
			t.Fatal("stale confirmation after " + cancel)
		}
	}
}
