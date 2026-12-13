// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
// GSLX680 report decoding for the opt-in J13 fallback. The controller
// must already be running the firmware for this exact digitizer.
package main

import (
	"encoding/binary"
	"errors"
	"io"
	"io/fs"
	"strconv"
	"strings"
)

const (
	maxTouches  = 10
	reportBytes = 4 + 4*maxTouches
	evSyn       = 0
	evKey       = 1
	evAbs       = 3
	btnTouch    = 330
	mtX         = 53
	mtY         = 54
)

type axes struct{ minX, maxX, minY, maxY int }
type point struct{ x, y int }

func touchAxes(s string) (axes, error) {
	parts := strings.Fields(s)
	if len(parts) != 4 {
		return axes{}, errors.New("touch fallback requires measured X and Y limits")
	}
	var bounds axes
	for n, v := range []*int{&bounds.minX, &bounds.maxX, &bounds.minY, &bounds.maxY} {
		i, err := strconv.ParseUint(parts[n], 10, 12)
		if err != nil {
			return axes{}, errors.New("expected 12-bit GSLX680 axis bounds")
		}
		*v = int(i)
	}
	if bounds.minX >= bounds.maxX || bounds.minY >= bounds.maxY {
		return axes{}, errors.New("empty GSLX680 axis range")
	}
	return bounds, nil
}

func checkTouchBus(root fs.FS) error {
	var gs702c bool
	for _, line := range strings.Split(attribute(root, "proc/cpuinfo"), "\n") {
		key, value, ok := strings.Cut(line, ":")
		if ok && strings.TrimSpace(key) == "Hardware" && strings.TrimSpace(value) == "gs702c" {
			gs702c = true
		}
	}
	if !gs702c || attribute(root, "sys/bus/i2c/devices/i2c-1/name") == "" {
		return errors.New("missing GS702C board or touchscreen adapter")
	}
	if _, err := fs.Stat(root, "sys/bus/i2c/devices/1-0040"); !errors.Is(err, fs.ErrNotExist) {
		return errors.New("the BSP already owns the touchscreen address or its status is unknown")
	}
	events, err := fs.ReadDir(root, "sys/class/input")
	if err != nil {
		return err
	}
	for _, event := range events {
		if !strings.HasPrefix(event.Name(), "event") {
			continue
		}
		name := strings.ToLower(attribute(root, "sys/class/input/"+event.Name()+"/device/name"))
		if name == "" || strings.Contains(name, "gslx680") || strings.Contains(name, "silead") {
			return errors.New("a Silead evdev driver is active or input discovery is incomplete")
		}
	}
	return nil
}

// The Silead report has a four-byte header and 12-bit little-endian
// Y/X coordinates. The upper nibbles hold soft-button and contact flags.
func contacts(report []byte, a axes) ([]point, error) {
	if len(report) != reportBytes || report[0] > maxTouches {
		return nil, errors.New("invalid GSLX680 report length or contact count")
	}
	points := make([]point, 0, report[0])
	for i := 0; i < int(report[0]); i++ {
		p := report[4+4*i:]
		if p[1]&0xf0 != 0 {
			continue // Capacitive buttons are not screen coordinates.
		}
		x := int(binary.LittleEndian.Uint16(p[2:]) & 0xfff)
		y := int(binary.LittleEndian.Uint16(p) & 0xfff)
		if x < a.minX || x > a.maxX || y < a.minY || y > a.maxY {
			return nil, errors.New("GSLX680 sample outside measured bounds")
		}
		points = append(points, point{x, y})
	}
	return points, nil
}

// Linux 3.4 uinput accepts a single native input_event per write. ARM32
// has an eight-byte timeval followed by type, code and a signed value.
func writeContacts(out io.Writer, points []point) error {
	event := func(kind, code uint16, value int) error {
		var data [16]byte
		binary.LittleEndian.PutUint16(data[8:], kind)
		binary.LittleEndian.PutUint16(data[10:], code)
		binary.LittleEndian.PutUint32(data[12:], uint32(value))
		n, err := out.Write(data[:])
		if err == nil && n != len(data) {
			return io.ErrShortWrite
		}
		return err
	}
	pressed := 0
	if len(points) > 0 {
		pressed = 1
	}
	if err := event(evKey, btnTouch, pressed); err != nil {
		return err
	}
	for _, p := range points {
		if err := event(evAbs, mtX, p.x); err != nil {
			return err
		}
		if err := event(evAbs, mtY, p.y); err != nil {
			return err
		}
		if err := event(evSyn, 2, 0); err != nil {
			return err
		} // SYN_MT_REPORT
	}
	return event(evSyn, 0, 0) // SYN_REPORT
}
