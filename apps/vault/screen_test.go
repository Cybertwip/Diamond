// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package main

import (
	"bytes"
	"fmt"
	"strings"
	"testing"
	"time"
)

func TestScreenCheck(t *testing.T) {
	s := store{t.TempDir()}
	check(t, s.setup([]byte(testPIN)))
	var c screenCheck
	var out bytes.Buffer
	parent := panel{width: 640, height: 480, ready: true, epoch: 9, page: confirm}
	now := time.Now()
	command := func(line string) {
		out.Reset()
		check(t, c.command(line, &parent, s, &out, now))
		if strings.Contains(out.String(), testPIN) {
			t.Fatal("PIN in display list")
		}
	}
	tap := func(id, button int) {
		t.Helper()
		if c.pad == nil {
			t.Fatal("no keypad")
		}
		r := c.pad.button(button)
		for _, ev := range []string{"DOWN", "UP"} {
			command(fmt.Sprintf("%d %s %d %d %d", id, ev, c.pad.epoch, r.x+r.w/2, r.y+r.h/2))
		}
	}
	command("1 RESUME")
	if !strings.HasPrefix(out.String(), "SCREEN 1 FRAME\nF ") {
		t.Fatal("missing frame")
	}
	command("2 DISABLE")
	command("1 CANCEL")
	if c.pad == nil || c.id != 2 || out.Len() != 0 {
		t.Fatal("stale request cancelled new check")
	}
	for _, digit := range testPIN {
		tap(2, strings.IndexRune(numbers, digit))
	}
	tap(2, 11)
	if out.String() != "SCREEN 2 OK\n" || c.pad != nil || parent.page != confirm || parent.epoch != 9 {
		t.Fatal("screen check changed the site request or failed")
	}
	command("2 RESUME")
	if out.Len() != 0 {
		t.Fatal("replayed request")
	}
	command("3 RESUME")
	tap(3, 12)
	if out.String() != "SCREEN 3 CANCEL\n" {
		t.Fatal("cancel")
	}
	command("4 RESUME")
	now = now.Add(time.Minute)
	command("4 DOWN 1 4 4")
	if out.String() != "SCREEN 4 CANCEL\n" {
		t.Fatal("timeout")
	}
	parent.ready = false
	command("5 RESUME")
	if out.String() != "SCREEN 5 UNAVAILABLE\n" {
		t.Fatal("missing PIN must not approve")
	}
}

func TestScreenPadRequiresCorrectPIN(t *testing.T) {
	s := store{t.TempDir()}
	check(t, s.setup([]byte(testPIN)))
	parent := panel{width: 640, height: 480, ready: true, pad: true}
	var c screenCheck
	var out bytes.Buffer
	now := time.Now()
	check(t, c.command("1 RESUME", &parent, s, &out, now))
	for _, key := range []int{304, 304, 304, 304, 304, 304, 105, 304} {
		if c.pad == nil {
			t.Fatal("unexpected close")
		}
		check(t, c.command(fmt.Sprintf("1 KEY %d %d", c.pad.epoch, key), &parent, s, &out, now))
	}
	if c.pad == nil || c.pad.used != 0 || c.pad.hint == "" || strings.Contains(out.String(), "SCREEN 1 OK") {
		t.Fatal("rejected PIN must leave keypad locked")
	}
}
