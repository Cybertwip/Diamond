// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package main

import (
	"encoding/binary"
	"errors"
	"fmt"
	"io"
	"io/fs"
	"strings"
	"time"
)

const (
	bootKeysWindow        = 6 * time.Second
	bootKeysHold          = 2 * time.Second
	bootKeysReleaseWindow = 8 * time.Second
	bootKeysReleaseStable = 100 * time.Millisecond
	bootKeysPoll          = 20 * time.Millisecond
	keyVolumeDown         = 114
	keyVolumeUp           = 115
)

type bootKeySample struct{ valid, up, down, interrupted bool }
type bootKeyDecision int

const (
	bootKeysObserve bootKeyDecision = iota
	bootKeysLatched
	bootKeysRequest
	bootKeysFinished
)

// Only monotonically measured, continuously observed physical states count.
// Latching never requests a reset until BOTH switches have been released.
type bootKeyPolicy struct {
	heldAt, releasedAt, latchedAt, last   time.Duration
	holding, releasing, latched, finished bool
}

func (p *bootKeyPolicy) observe(at time.Duration, s bootKeySample) bootKeyDecision {
	if p.finished {
		return bootKeysFinished
	}
	if at < 0 || at < p.last {
		p.finished = true
		return bootKeysFinished
	}
	p.last = at
	if p.latched {
		if !s.valid || at-p.latchedAt >= bootKeysReleaseWindow {
			p.finished = true
			return bootKeysFinished
		}
		if s.interrupted {
			p.releasing = false
		}
		if !s.up && !s.down {
			if !p.releasing {
				p.releasedAt = at
				p.releasing = true
			}
			if at-p.releasedAt >= bootKeysReleaseStable {
				p.finished = true
				return bootKeysRequest
			}
		} else {
			p.releasing = false
		}
		return bootKeysObserve
	}
	if at >= bootKeysWindow {
		p.finished = true
		return bootKeysFinished
	}
	if !s.valid || s.interrupted || !s.up || !s.down {
		p.holding = false
	}
	if s.valid && s.up && s.down {
		if !p.holding {
			p.heldAt = at
			p.holding = true
		}
		if at-p.heldAt >= bootKeysHold {
			p.latched = true
			p.latchedAt = at
			p.releasing = false
			return bootKeysLatched
		}
	}
	return bootKeysObserve
}

type bootKeySource interface {
	sample() (bootKeySample, error)
	close() error
}

func watchBootKeyWindow(source bootKeySource, now func() time.Time, sleep func(time.Duration), output io.Writer, action func() error) error {
	defer source.close()
	start := now()
	policy := bootKeyPolicy{}
	fmt.Fprintln(output, "Boot keys: hold Volume+ and Volume- together for 2 seconds, then release both for EDL.")
	for {
		s, err := source.sample()
		if err != nil {
			return fmt.Errorf("boot keys canceled: %w", err)
		}
		switch policy.observe(now().Sub(start), s) {
		case bootKeysLatched:
			fmt.Fprintln(output, "Boot keys: EDL selected. Release BOTH volume buttons now.")
		case bootKeysRequest:
			fmt.Fprintln(output, "Boot keys: both released; making one EDL request.")
			if err := action(); err != nil {
				return fmt.Errorf("boot key EDL request returned: %w", err)
			}
			return errors.New("boot key EDL request returned; entry is not confirmed and will not be retried")
		case bootKeysFinished:
			if policy.latched {
				fmt.Fprintln(output, "Boot keys: release window expired or input lost; continuing normal boot.")
			} else {
				fmt.Fprintln(output, "Boot keys: no completed hold; continuing normal boot.")
			}
			return nil
		}
		sleep(bootKeysPoll)
	}
}

func identifyBootKeyBoard(files fs.FS) error {
	data, err := readAttribute(files, "sys/firmware/devicetree/base/compatible")
	if err != nil {
		return fmt.Errorf("boot keys require the Alcatel 9006W mainline device tree: %w", err)
	}
	board, soc := false, false
	for _, token := range strings.Split(string(data), "\x00") {
		board = board || token == "alcatel,9006w"
		soc = soc || token == "qcom,msm8916"
	}
	if !board || !soc {
		return errors.New("boot keys require the Alcatel 9006W/MSM8916 board profile")
	}
	return nil
}

// ARM32 struct input_event is two 32-bit timeval fields followed by type,
// code and value. Keep queue handling testable without opening an evdev node.
type bootKeyQueue struct {
	dropping, resync bool
	pressed          bool
}

func (q *bootKeyQueue) consume(events []byte, key uint16) (bool, error) {
	if len(events)%16 != 0 {
		return false, errors.New("incomplete ARM input-event record")
	}
	interrupted := false
	for off := 0; off < len(events); off += 16 {
		kind := binary.LittleEndian.Uint16(events[off+8:])
		code := binary.LittleEndian.Uint16(events[off+10:])
		value := int32(binary.LittleEndian.Uint32(events[off+12:]))
		if kind == 0 && code == 3 {
			q.dropping = true
			q.resync = true
			interrupted = true
			continue
		}
		if q.dropping {
			interrupted = true
			if kind == 0 && code == 0 {
				q.dropping = false
			}
			continue
		}
		if kind == 1 && code == key {
			if value < 0 || value > 2 {
				return false, errors.New("invalid physical key event value")
			}
			if value == 0 {
				q.pressed = false
				interrupted = true
			} else if value == 1 {
				q.pressed = true
			}
		}
	}
	return interrupted, nil
}

func nativeBootKeyRole(name, phys, bus, sysdev, node, driver string, compatible []byte) uint16 {
	if !strings.HasPrefix(sysdev, "/sys/devices/platform/") || strings.Contains(sysdev, "/usb") {
		return 0
	}
	has := func(want string) bool {
		for _, v := range strings.Split(string(compatible), "\x00") {
			if v == want {
				return true
			}
		}
		return false
	}
	if name == "Diamond Pixi7 volume keys" && phys == "gpio-keys/input0" && bus == "0019" && node == "/sys/firmware/devicetree/base/gpio-keys" && has("gpio-keys") && driver == "gpio-keys" {
		return keyVolumeUp
	}
	if name == "pm8941_resin" && phys == "pm8941_resin/input0" && (bus == "0000" || bus == "0019") && node == "/sys/firmware/devicetree/base/soc@0/spmi@200f000/pmic@0/pon@800/resin" && has("qcom,pm8941-resin") && driver == "pm8941-pwrkey" {
		return keyVolumeDown
	}
	return 0
}
