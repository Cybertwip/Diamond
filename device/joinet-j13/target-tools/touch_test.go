// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package main

import (
	"bytes"
	"encoding/binary"
	"reflect"
	"testing"
	"testing/fstest"
)

func TestTouchRequiresUnclaimedGS702CBus(t *testing.T) {
	const adapter = "sys/bus/i2c/devices/i2c-1/name"
	const name = "sys/class/input/event0/device/name"
	root := fstest.MapFS{
		"proc/cpuinfo": {Data: []byte("Hardware\t: gs702c\n")},
		adapter:        {Data: []byte("Actions I2C adapter")},
		name:           {Data: []byte("atc260x_onoff\n")},
	}
	if err := checkTouchBus(root); err != nil {
		t.Fatal(err)
	}
	for path, data := range map[string]string{
		"sys/bus/i2c/devices/1-0040/name": "gslX680",
		"proc/cpuinfo":                    "Hardware\t: other\n",
		adapter:                           "",
		name:                              "gslX680",
	} {
		before := root[path]
		root[path] = &fstest.MapFile{Data: []byte(data)}
		if err := checkTouchBus(root); err == nil {
			t.Errorf("accepted an ineligible device at %s", path)
		}
		if before != nil {
			root[path] = before
		} else {
			delete(root, path)
		}
	}
}

func TestGSLX680Report(t *testing.T) {
	for _, v := range []string{"", "0 1 2", "0 2048 4 4", "0 4096 0 1", "-1 2 0 1"} {
		if _, err := touchAxes(v); err == nil {
			t.Errorf("accepted bounds %q", v)
		}
	}
	a, err := touchAxes("0 2048 0 2048\n")
	if err != nil {
		t.Fatal(err)
	}
	frame := [reportBytes]byte{
		3, 0, 0, 0,
		0, 8, 0, 0x14, // Y=2048, X=1024, controller ID=1
		1, 0, 15, 0xa0, // Y=1, X=15, controller ID=10
		0, 0x10, 0, 0, // soft button
	}
	points, err := contacts(frame[:], a)
	if err != nil || !reflect.DeepEqual(points, []point{{1024, 2048}, {15, 1}}) {
		t.Fatalf("unexpected points %v: %v", points, err)
	}
	if _, err = contacts(frame[:reportBytes-1], a); err == nil {
		t.Fatal("accepted a short read")
	}
	frame[4] = 1
	if _, err = contacts(frame[:], a); err == nil {
		t.Fatal("accepted Y past the measured maximum")
	}
	frame[0] = maxTouches + 1
	if _, err = contacts(frame[:], a); err == nil {
		t.Fatal("accepted invalid contact count")
	}
}

func TestARM32TypeAContactAndRelease(t *testing.T) {
	var out bytes.Buffer
	if err := writeContacts(&out, []point{{7, 10}, {1024, 2048}}); err != nil {
		t.Fatal(err)
	}
	if err := writeContacts(&out, nil); err != nil {
		t.Fatal(err)
	}
	want := [][3]uint32{
		{1, 330, 1},
		{3, 53, 7}, {3, 54, 10}, {0, 2, 0},
		{3, 53, 1024}, {3, 54, 2048}, {0, 2, 0},
		{0, 0, 0}, {1, 330, 0}, {0, 0, 0},
	}
	if out.Len() != len(want)*16 {
		t.Fatalf("unexpected input event length %d", out.Len())
	}
	le := binary.LittleEndian
	for i, w := range want {
		buf := out.Next(16)
		got := [3]uint32{uint32(le.Uint16(buf[8:])), uint32(le.Uint16(buf[10:])), le.Uint32(buf[12:])}
		if w != got {
			t.Errorf("event %d got %v, want %v", i, got, w)
		}
	}
}
