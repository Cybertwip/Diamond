// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package main

import (
	"errors"
	"io/fs"
	"strings"
	"time"
)

const keyPower = 116

// Prefer physical cable presence. Our PM8916 monitor reports VBUS via
// online on kernels without a separate present attribute. A failed read
// or an indeterminate value must never count toward the unplug timer.
func chargerInput(files fs.FS) int {
	const supply = "sys/class/power_supply/pm8916-usb/"
	data, err := readAttribute(files, supply+"present")
	if errors.Is(err, fs.ErrNotExist) {
		data, err = readAttribute(files, supply+"online")
	}
	if err == nil {
		switch strings.TrimSpace(string(data)) {
		case "1":
			return 1
		case "0":
			return 0
		}
	}
	return -1
}

func nativeChargePowerKeyRole(name, phys, bus, sysdev, node, driver string, compatible []byte) uint16 {
	if !strings.HasPrefix(sysdev, "/sys/devices/platform/") || strings.Contains(sysdev, "/usb") ||
		name != "pm8941_pwrkey" || phys != "pm8941_pwrkey/input0" || (bus != "0000" && bus != "0019") ||
		node != "/sys/firmware/devicetree/base/soc@0/spmi@200f000/pmic@0/pon@800/pwrkey" || driver != "pm8941-pwrkey" {
		return 0
	}
	for _, token := range strings.Split(string(compatible), "\x00") {
		if token == "qcom,pm8941-pwrkey" {
			return keyPower
		}
	}
	return 0
}

type chargeModeDecision int

const (
	chargeModeWait chargeModeDecision = iota
	chargeModeBoot
	chargeModePoweroff
)

type chargeModePolicy struct {
	heldAt, offlineAt                      time.Time
	keyHeld, keyLatched, offline, sawInput bool
}

// Only a complete physical power-key press/release or an observed removal of
// previously present external power can leave this mode. Unknown USB telemetry
// never authorizes a shutdown. A short USB interruption must not shut down.
func (p *chargeModePolicy) observe(now time.Time, pressed, valid, interrupted bool, online int) chargeModeDecision {
	if !valid || interrupted && pressed {
		p.keyHeld, p.keyLatched = false, false
	}
	if valid && pressed {
		if !p.keyHeld {
			p.keyHeld, p.heldAt = true, now
		}
		if now.Sub(p.heldAt) >= 500*time.Millisecond {
			p.keyLatched = true
		}
	} else if valid && !pressed && p.keyLatched {
		return chargeModeBoot
	} else {
		p.keyHeld, p.keyLatched = false, false
	}
	if online == 1 {
		p.sawInput, p.offline = true, false
	} else if online == 0 && p.sawInput {
		if !p.offline {
			p.offline, p.offlineAt = true, now
		}
		if !pressed && valid && now.Sub(p.offlineAt) >= 3*time.Second {
			return chargeModePoweroff
		}
	} else {
		p.offline = false
	}
	return chargeModeWait
}
