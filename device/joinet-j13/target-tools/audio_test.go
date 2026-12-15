// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package main

import (
	"bytes"
	"encoding/binary"
	"errors"
	"io"
	"reflect"
	"testing"
	"testing/fstest"
	"time"
)

type testAudio struct {
	bytes.Buffer
	settings [][2]int64
	failAt   uintptr
	short    bool
	closed   bool
}

func (d *testAudio) set(request uintptr, v int32) error {
	d.settings = append(d.settings, [2]int64{int64(request), int64(v)})
	if request == d.failAt {
		return errors.New("unsupported")
	}
	return nil
}
func (d *testAudio) Write(b []byte) (int, error) {
	if d.short {
		return len(b) - 4, nil
	}
	return d.Buffer.Write(b)
}
func (d *testAudio) Close() error { d.closed = true; return nil }

func TestAudioAnalogPlaybackAndJackChanges(t *testing.T) {
	var devices []*testAudio
	p := audioPlayer{open: func() (audioDevice, error) {
		d := &testAudio{}
		devices = append(devices, d)
		return d, nil
	}}
	p.Gain = 84
	root := fstest.MapFS{}
	for _, tc := range []struct {
		value, route string
		count        int
	}{
		{"0\n", "speaker", 1}, {"0", "speaker", 1}, {"1\n", "headphones", 2},
		{"2", "headphones", 2}, {"0", "speaker", 3}, {"", "automatic", 4},
	} {
		root["sys/class/switch/h2w/state"] = &fstest.MapFile{Data: []byte(tc.value)}
		p.route(audioRoute(root))
		block := audioBlock{0x00, 0x80, 0xff, 0x7f}
		original := block
		if err := p.play(&block); err != nil {
			t.Fatal(err)
		}
		if !p.Playing || !p.Available || p.Route != tc.route || len(devices) != tc.count {
			t.Fatal(p.audioStatus, len(devices))
		}
		current := devices[len(devices)-1]
		want := [][2]int64{{0xffff0000, 0}, {0xc0045002, 44100}, {0xc0045006, 2}, {0xc004500a, 0x40009}}
		if !reflect.DeepEqual(current.settings, want) || current.closed || !bytes.HasSuffix(current.Bytes(), original[:]) {
			t.Fatal(current.settings)
		}
		for _, previous := range devices[:len(devices)-1] {
			if !previous.closed {
				t.Fatal("left the previous route open")
			}
		}
	}
	p.close()
	if p.Playing || !devices[len(devices)-1].closed {
		t.Fatal("idle device left open")
	}
}

func TestAudioGainAndChime(t *testing.T) {
	d := &testAudio{}
	p := audioPlayer{open: func() (audioDevice, error) { return d, nil }}
	if p.test() == nil || p.device != nil {
		t.Fatal("muted test unexpectedly opened the device")
	}
	b := audioBlock{0xff, 0x7f, 0, 0x80}
	if err := p.play(&b); err != nil || b != (audioBlock{}) {
		t.Fatal("gain zero must be silent", err)
	}
	p.Gain = 42
	b = audioBlock{0xff, 0x7f, 0, 0x80}
	if err := p.play(&b); err != nil || b != (audioBlock{0xff, 0x1f, 0, 0xe0}) {
		t.Fatal("incorrect stereo attenuation", err)
	}
	if p.test() == nil {
		t.Fatal("chime must not overwrite app playback")
	}
	p.close()
	d = &testAudio{}
	if err := p.test(); err != nil {
		t.Fatal(err)
	}
	data := d.Bytes()
	if len(data) != 16*len(b) || bytes.Equal(data, make([]byte, len(data))) {
		t.Fatal("empty test chime")
	}
	for i := 0; i < len(data); i += 4 {
		s := int16(binary.LittleEndian.Uint16(data[i:]))
		if s > 1250 || s < -1250 || s != int16(binary.LittleEndian.Uint16(data[i+2:])) {
			t.Fatal("bad test amplitude or balance")
		}
	}
	if binary.LittleEndian.Uint32(data) != 0 || binary.LittleEndian.Uint32(data[len(data)-4:]) != 0 {
		t.Fatal("test should fade in and out")
	}
}

func TestAudioFaultsAndRecovery(t *testing.T) {
	for _, bad := range []string{"", "01", "+1", "-1", "85", "42.5", " 1", "test\n"} {
		if _, err := gainValue(bad); err == nil {
			t.Fatal("accepted gain", bad)
		}
	}
	for _, good := range []string{"0", "42", "84"} {
		if _, err := gainValue(good); err != nil {
			t.Fatal(err)
		}
	}
	var d *testAudio
	opens := 0
	p := audioPlayer{open: func() (audioDevice, error) {
		opens++
		if d == nil {
			return nil, errors.New("no card")
		}
		return d, nil
	}}
	if p.prepare() == nil || p.Available || p.Problem == "" {
		t.Fatal("missing hardware appeared ready")
	}
	if p.prepare() == nil || opens != 1 {
		t.Fatal("spinning on failed card")
	}
	for _, request := range []uintptr{actOutput, actRate, actChannels, actFragment} {
		p.retry = time.Time{}
		d = &testAudio{failAt: request}
		if p.play(&audioBlock{}) == nil || !d.closed || d.Len() != 0 || p.Available {
			t.Fatal("playback after failed setup", request)
		}
	}
	p.retry = time.Time{}
	d = &testAudio{short: true}
	if err := p.play(&audioBlock{}); !errors.Is(err, io.ErrShortWrite) || !d.closed || p.Playing || p.Available {
		t.Fatal(err)
	}
	p.retry = time.Time{}
	d = &testAudio{}
	if err := p.play(&audioBlock{}); err != nil || !p.Playing || !p.Available || p.Problem != "" {
		t.Fatal("playback did not recover", err)
	}
}

func TestAudioReportWorksWithoutALSACard(t *testing.T) {
	root := fstest.MapFS{
		"sys/class/actsnd/actsnd/dev":   {Data: []byte("14:0\n")},
		"run/diamond-audio/status.json": {Data: []byte(`{"available":true,"route":"headphones","gain":42,"playing":true}`)},
	}
	r := driverReport(root)
	s := r["audio_route"].(audioStatus)
	if r["audio_cards"] != "" || r["actsnd"] != "14:0" || s.Route != "headphones" || !s.Playing || !s.Available || s.Gain != 42 {
		t.Fatal(r)
	}
	delete(root, "run/diamond-audio/status.json")
	if audioReport(root).Available {
		t.Fatal("missing service reported ready")
	}
}
