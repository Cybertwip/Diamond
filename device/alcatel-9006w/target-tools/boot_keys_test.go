// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package main

import (
	"bytes"
	"encoding/binary"
	"errors"
	"io"
	"strings"
	"testing"
	"testing/fstest"
	"time"
)

var bothBootKeys = bootKeySample{valid: true, up: true, down: true}
var releasedBootKeys = bootKeySample{valid: true}

func TestBootKeyHoldNeedsStableRelease(t *testing.T) {
	p := bootKeyPolicy{}
	for _, v := range []struct {
		ms   int
		s    bootKeySample
		want bootKeyDecision
	}{{0, bothBootKeys, bootKeysObserve}, {1999, bothBootKeys, bootKeysObserve}, {2000, bothBootKeys, bootKeysLatched}, {3000, bothBootKeys, bootKeysObserve}, {3100, bootKeySample{valid: true, up: true}, bootKeysObserve}, {3200, releasedBootKeys, bootKeysObserve}, {3299, releasedBootKeys, bootKeysObserve}, {3300, releasedBootKeys, bootKeysRequest}, {3400, releasedBootKeys, bootKeysFinished}} {
		if got := p.observe(time.Duration(v.ms)*time.Millisecond, v.s); got != v.want {
			t.Fatalf("at %d: %v want%v", v.ms, got, v.want)
		}
	}
}
func TestBootKeyReleaseRepressRestartsHold(t *testing.T) {
	p := bootKeyPolicy{}
	p.observe(0, bothBootKeys)
	p.observe(1800*time.Millisecond, bootKeySample{valid: true, down: true})
	if p.observe(1900*time.Millisecond, bothBootKeys) != bootKeysObserve {
		t.Fatal("early latch")
	}
	if p.observe(2000*time.Millisecond, bothBootKeys) != bootKeysObserve {
		t.Fatal("inherited interrupted hold")
	}
	if p.observe(3900*time.Millisecond, bothBootKeys) != bootKeysLatched {
		t.Fatal("new continuous hold absent")
	}
}
func TestQueuedReleaseAndDroppedEventsResetHold(t *testing.T) {
	for _, s := range []bootKeySample{{valid: true, up: true, down: true, interrupted: true}, {valid: false}} {
		p := bootKeyPolicy{}
		p.observe(0, bothBootKeys)
		p.observe(1900*time.Millisecond, s)
		if p.observe(2*time.Second, bothBootKeys) != bootKeysObserve {
			t.Fatal("interrupted hold triggered")
		}
	}
}
func TestBootKeyNoLatchOutsideWindow(t *testing.T) {
	for _, s := range []bootKeySample{{}, {valid: true, up: true}, releasedBootKeys, bothBootKeys} {
		p := bootKeyPolicy{}
		if p.observe(6*time.Second, s) != bootKeysFinished {
			t.Fatal("unbounded startup window")
		}
	}
}
func TestLatchedKeysMustReleaseBeforeDeadline(t *testing.T) {
	for _, s := range []bootKeySample{{}, bothBootKeys, releasedBootKeys} {
		p := bootKeyPolicy{}
		p.observe(0, bothBootKeys)
		p.observe(2*time.Second, bothBootKeys)
		if p.observe(10*time.Second, s) != bootKeysFinished {
			t.Fatal("unbounded release wait")
		}
	}
}
func TestClockBackwardsCancelsBootChord(t *testing.T) {
	p := bootKeyPolicy{}
	p.observe(time.Second, bothBootKeys)
	if p.observe(0, bothBootKeys) != bootKeysFinished {
		t.Fatal("nonmonotonic clock accepted")
	}
}
func TestLateKeyPairDoesNotInheritHold(t *testing.T) {
	p := bootKeyPolicy{}
	p.observe(0, bootKeySample{})
	p.observe(time.Second, bothBootKeys)
	if p.observe(2*time.Second, bothBootKeys) != bootKeysObserve {
		t.Fatal("hold began before physical pair")
	}
	if p.observe(3*time.Second, bothBootKeys) != bootKeysLatched {
		t.Fatal("late pair failed")
	}
}
func TestLatchedInputLossCancels(t *testing.T) {
	p := bootKeyPolicy{}
	p.observe(0, bothBootKeys)
	p.observe(2*time.Second, bothBootKeys)
	if p.observe(3*time.Second, bootKeySample{}) != bootKeysFinished {
		t.Fatal("input loss retained request")
	}
}
func eventRecord(kind, code uint16, value int32) []byte {
	b := make([]byte, 16)
	binary.LittleEndian.PutUint16(b[8:], kind)
	binary.LittleEndian.PutUint16(b[10:], code)
	binary.LittleEndian.PutUint32(b[12:], uint32(value))
	return b
}
func TestBootKeyQueueReleaseRepressAndAutorepeat(t *testing.T) {
	q := bootKeyQueue{pressed: true}
	b := append(eventRecord(1, keyVolumeUp, 0), eventRecord(1, keyVolumeUp, 1)...)
	r, e := q.consume(b, keyVolumeUp)
	if e != nil || !r || !q.pressed {
		t.Fatal("queued short release ignored")
	}
	r, e = q.consume(eventRecord(1, keyVolumeUp, 2), keyVolumeUp)
	if e != nil || r || !q.pressed {
		t.Fatal("autorepeat altered hold")
	}
	r, e = q.consume(eventRecord(1, keyVolumeUp, 0), keyVolumeUp)
	if e != nil || !r || q.pressed {
		t.Fatal("release did not update retained key state")
	}
	_, e = q.consume(eventRecord(1, keyVolumeDown, 1), keyVolumeUp)
	if e != nil || q.pressed {
		t.Fatal("other key altered retained state")
	}
}
func TestBootKeyQueueDropResynchronizes(t *testing.T) {
	q := bootKeyQueue{}
	r, e := q.consume(eventRecord(0, 3, 0), keyVolumeUp)
	if e != nil || !r || !q.dropping || !q.resync {
		t.Fatal("drop ignored")
	}
	r, e = q.consume(eventRecord(1, keyVolumeUp, 1), keyVolumeUp)
	if e != nil || !r || !q.dropping {
		t.Fatal("drop cleared early")
	}
	r, e = q.consume(eventRecord(0, 0, 0), keyVolumeUp)
	if e != nil || !r || q.dropping || !q.resync {
		t.Fatal("report did not resync")
	}
}

func TestBootKeyQueuedReleaseCannotInheritSnapshotHold(t *testing.T) {
	q := bootKeyQueue{pressed: true}
	p := bootKeyPolicy{}
	p.observe(0, bothBootKeys)
	// A release followed by a press between polls must restart the hold,
	// even though the final EVIOCGKEY-style state would still be pressed.
	interrupted, err := q.consume(append(eventRecord(1, keyVolumeUp, 0), eventRecord(1, keyVolumeUp, 1)...), keyVolumeUp)
	if err != nil || !interrupted || !q.pressed {
		t.Fatal("native edge history was lost")
	}
	if p.observe(2*time.Second, bootKeySample{valid: true, up: q.pressed, down: true, interrupted: interrupted}) != bootKeysObserve {
		t.Fatal("release/repress falsely completed a continuous hold")
	}
	if p.observe(3999*time.Millisecond, bothBootKeys) != bootKeysObserve || p.observe(4*time.Second, bothBootKeys) != bootKeysLatched {
		t.Fatal("fresh hold timing was not enforced")
	}
}
func TestBootKeyQueueMalformedFails(t *testing.T) {
	for _, b := range [][]byte{make([]byte, 15), eventRecord(1, keyVolumeDown, -1), eventRecord(1, keyVolumeDown, 3)} {
		q := bootKeyQueue{}
		if _, e := q.consume(b, keyVolumeDown); e == nil {
			t.Fatal("malformed event accepted")
		}
	}
}

type fakeBootKeySource struct {
	sampleFn func() (bootKeySample, error)
	closed   bool
}

func (f *fakeBootKeySource) sample() (bootKeySample, error) { return f.sampleFn() }
func (f *fakeBootKeySource) close() error                   { f.closed = true; return nil }
func TestBootKeyAlreadyHeldRequestsOnceAfterRelease(t *testing.T) {
	tick := time.Duration(0)
	calls := 0
	failure := errors.New("injected kernel rejection")
	f := &fakeBootKeySource{sampleFn: func() (bootKeySample, error) {
		if tick < 3*time.Second {
			return bothBootKeys, nil
		}
		return releasedBootKeys, nil
	}}
	e := watchBootKeyWindow(f, func() time.Time { return time.Unix(0, 0).Add(tick) }, func(d time.Duration) { tick += d }, io.Discard, func() error { calls++; return failure })
	if !errors.Is(e, failure) || calls != 1 || !f.closed {
		t.Fatalf("returned action retried/leaked: calls%d err%v", calls, e)
	}
}
func TestBootKeyReadErrorNeverRequests(t *testing.T) {
	tick := time.Duration(0)
	f := &fakeBootKeySource{sampleFn: func() (bootKeySample, error) {
		if tick < time.Second {
			return bothBootKeys, nil
		}
		return bootKeySample{}, errors.New("device removed")
	}}
	e := watchBootKeyWindow(f, func() time.Time { return time.Unix(0, 0).Add(tick) }, func(d time.Duration) { tick += d }, io.Discard, func() error { t.Fatal("removed device reset"); return nil })
	if e == nil || !f.closed {
		t.Fatal("read error lost")
	}
}
func TestBootKeysUnsupportedOrUnprivilegedHasNoProbe(t *testing.T) {
	for _, support := range []bool{true, false} {
		files := &observedFS{FS: fstest.MapFS{}}
		e := run([]string{"boot-keys"}, io.Discard, dependencies{files: files, rebootSupported: support, identity: func() (int, int) { return 1000, 1000 }, bootKeys: func(io.Writer) error { t.Fatal("invalid host routed"); return nil }})
		if e == nil || len(files.opened) > 0 {
			t.Fatal("host/user guard missing")
		}
	}
}
func TestBootKeysRejectsOtherQualcommBoard(t *testing.T) {
	files := fstest.MapFS{"sys/firmware/devicetree/base/compatible": {Data: []byte("qcom,msm8916-mtp\x00qcom,msm8916\x00")}}
	if e := identifyBootKeyBoard(files); e == nil {
		t.Fatal("other board accepted")
	}
}
func TestBootKeysAcceptsExactBoardAndRoutesOnlyWatcher(t *testing.T) {
	files := fstest.MapFS{"sys/firmware/devicetree/base/compatible": {Data: []byte("alcatel,9006w\x00qcom,msm8916\x00")}}
	n := 0
	e := run([]string{"boot-keys"}, io.Discard, dependencies{files: files, rebootSupported: true, identity: func() (int, int) { return 0, 0 }, bootKeys: func(io.Writer) error { n++; return nil }, reboot: func() error { t.Fatal("command shortcut bypassed watcher"); return nil }})
	if e != nil || n != 1 {
		t.Fatalf("bad routing%v", e)
	}
}
func TestBootKeyNativeIdentity(t *testing.T) {
	base := []string{"Diamond Pixi7 volume keys", "gpio-keys/input0", "0019", "/sys/devices/platform/gpio-keys/input/input0", "/sys/firmware/devicetree/base/gpio-keys", "gpio-keys"}
	role := func(b []string, compat string) uint16 {
		return nativeBootKeyRole(b[0], b[1], b[2], b[3], b[4], b[5], []byte(compat))
	}
	if role(base, "gpio-keys\x00") != keyVolumeUp {
		t.Fatal("native up rejected")
	}
	for index, replacement := range map[int]string{0: "Goodix Capacitive TouchScreen", 1: "usb/input0", 2: "0003", 3: "/sys/devices/virtual/input/input0", 4: "/sys/firmware/devicetree/base/foreign", 5: "uinput"} {
		b := append([]string(nil), base...)
		b[index] = replacement
		if role(b, "gpio-keys\x00") != 0 {
			t.Fatalf("spoof accepted index%d", index)
		}
	}
	usb := append([]string(nil), base...)
	usb[3] = "/sys/devices/platform/soc/usb1/input/input0"
	if role(usb, "gpio-keys\x00") != 0 {
		t.Fatal("USB spoof accepted")
	}
	if role(base, "gpio-keys-spoof\x00") != 0 {
		t.Fatal("compatible substring accepted")
	}
	down := []string{"pm8941_resin", "pm8941_resin/input0", "0000", "/sys/devices/platform/soc@0/200f000.spmi/input/input1", "/sys/firmware/devicetree/base/soc@0/spmi@200f000/pmic@0/pon@800/resin", "pm8941-pwrkey"}
	if role(down, "qcom,pm8941-resin\x00") != keyVolumeDown {
		t.Fatal("native resin rejected")
	}
}
func TestEDLReadinessV2Accepted(t *testing.T) {
	files := fstest.MapFS{edlReadyPath: {Data: []byte(edlReadyABIv2 + "\n")}}
	s, e := identifyEDLHandler(files)
	if e != nil || !strings.Contains(s, edlReadyABIv2) {
		t.Fatalf("v2 rejected %v %s", e, s)
	}
}
func TestBootKeyExpiredWindowContinuesWithoutReset(t *testing.T) {
	tick := time.Duration(0)
	var log bytes.Buffer
	f := &fakeBootKeySource{sampleFn: func() (bootKeySample, error) { return releasedBootKeys, nil }}
	e := watchBootKeyWindow(f, func() time.Time { return time.Unix(0, 0).Add(tick) }, func(d time.Duration) { tick += d }, &log, func() error { t.Fatal("normal boot reset"); return nil })
	if e != nil || tick != bootKeysWindow || !strings.Contains(log.String(), "continuing normal boot") {
		t.Fatal("boot not bounded")
	}
}
