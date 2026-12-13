// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package main

import (
	"testing"
	"testing/fstest"
	"time"
)

func TestChargerInput(t *testing.T) {
	const usb = "sys/class/power_supply/pm8916-usb/"
	for _, tc := range []struct {
		present, online string
		want            int
	}{
		{"1", "0", 1}, {"0", "1", 0}, {"", "1", 1}, {"", "0", 0},
		{"unknown", "0", -1}, {"", "2", -1}, {"", "", -1},
	} {
		files := fstest.MapFS{}
		for name, value := range map[string]string{"present": tc.present, "online": tc.online} {
			if value != "" {
				files[usb+name] = &fstest.MapFile{Data: []byte(value + "\n")}
			}
		}
		if got := chargerInput(files); got != tc.want {
			t.Errorf("present=%q online=%q got %d, want %d", tc.present, tc.online, got, tc.want)
		}
	}
}

func TestChargeModePhysicalKeyAndUnplug(t *testing.T) {
	start := time.Unix(0, 0)
	p := chargeModePolicy{}
	if p.observe(start, false, true, false, 0) != chargeModeWait || p.observe(start.Add(5*time.Second), false, true, false, 0) != chargeModeWait {
		t.Fatal("initial absence must not request shutdown")
	}
	if p.observe(start.Add(6*time.Second), false, true, false, 1) != chargeModeWait {
		t.Fatal("attachment changed mode")
	}
	if p.observe(start.Add(7*time.Second), false, true, false, 0) != chargeModeWait || p.observe(start.Add(9*time.Second), false, true, false, 0) != chargeModeWait {
		t.Fatal("short detach powered off")
	}
	if p.observe(start.Add(10*time.Second), false, true, false, -1) != chargeModeWait {
		t.Fatal("unknown powered off")
	}
	if p.observe(start.Add(11*time.Second), false, true, false, 0) != chargeModeWait || p.observe(start.Add(14*time.Second), false, true, false, 0) != chargeModePoweroff {
		t.Fatal("confirmed detach did not request poweroff")
	}
	p = chargeModePolicy{}
	if p.observe(start, true, true, false, 1) != chargeModeWait || p.observe(start.Add(600*time.Millisecond), true, true, false, 1) != chargeModeWait || p.observe(start.Add(700*time.Millisecond), false, true, true, 1) != chargeModeBoot {
		t.Fatal("completed key press did not continue boot")
	}
	p = chargeModePolicy{}
	p.observe(start, true, true, false, 1)
	if p.observe(start.Add(time.Second), false, false, true, 1) != chargeModeWait || p.observe(start.Add(2*time.Second), false, true, false, 1) != chargeModeWait {
		t.Fatal("lost input authorized boot")
	}
}
func TestChargeModePowerKeyNativeIdentity(t *testing.T) {
	node := "/sys/firmware/devicetree/base/soc@0/spmi@200f000/pmic@0/pon@800/pwrkey"
	if nativeChargePowerKeyRole("pm8941_pwrkey", "pm8941_pwrkey/input0", "0000", "/sys/devices/platform/soc@0/200f000.spmi/input/input0", node, "pm8941-pwrkey", []byte("qcom,pm8941-pwrkey\x00")) != keyPower {
		t.Fatal("native key rejected")
	}
	if nativeChargePowerKeyRole("pm8941_pwrkey", "pm8941_pwrkey/input0", "0000", "/sys/devices/platform/soc/usb/input/input0", node, "pm8941-pwrkey", []byte("qcom,pm8941-pwrkey\x00")) != 0 {
		t.Fatal("USB key accepted")
	}
}
