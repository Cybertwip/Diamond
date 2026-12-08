// SPDX-License-Identifier: BSD-3-Clause
package qdl

import (
	"context"
	"errors"
	"testing"
)

func TestSelectedUSBIdentityCannotChangeAcrossConfirmation(t *testing.T) {
	expected := DeviceInfo{
		ID: "usb:001:002:0", Serial: "ABC123", VendorID: 0x05c6, ProductID: 0x9008,
		Bus: 1, Address: 2, Interface: 0, AltSetting: 0, Configuration: 1,
		InEndpoint: 0x83, OutEndpoint: 0x05, InMaxPacketSize: 512, OutMaxPacketSize: 512,
		PortPath: "001-2.3",
	}
	if err := verifyDeviceIdentity(expected, expected); err != nil {
		t.Fatal(err)
	}
	for _, test := range []struct {
		name   string
		change func(*DeviceInfo)
	}{
		{"replacement serial", func(d *DeviceInfo) { d.Serial = "OTHER" }},
		{"serial no longer readable", func(d *DeviceInfo) { d.Serial = "" }},
		{"changed product", func(d *DeviceInfo) { d.ProductID = 0x900e }},
		{"changed interface", func(d *DeviceInfo) { d.Interface = 1 }},
		{"changed alternate", func(d *DeviceInfo) { d.AltSetting = 1 }},
		{"changed configuration", func(d *DeviceInfo) { d.Configuration = 2 }},
		{"changed input endpoint", func(d *DeviceInfo) { d.InEndpoint = 0x81 }},
		{"changed output endpoint", func(d *DeviceInfo) { d.OutEndpoint = 0x01 }},
		{"changed packet size", func(d *DeviceInfo) { d.OutMaxPacketSize = 64 }},
		{"changed port topology", func(d *DeviceInfo) { d.PortPath = "001-4.1" }},
	} {
		t.Run(test.name, func(t *testing.T) {
			observed := expected
			test.change(&observed)
			if err := verifyDeviceIdentity(expected, observed); !errors.Is(err, ErrDeviceChanged) {
				t.Fatalf("identity change was accepted: %v", err)
			}
		})
	}
}

func TestSelectedUSBOpenHonorsCancellationBeforeUSBAccess(t *testing.T) {
	ctx, cancel := context.WithCancel(context.Background())
	cancel()
	if _, err := OpenSelectedDevice(ctx, DeviceInfo{ID: "usb:001:002:0"}); !errors.Is(err, context.Canceled) {
		t.Fatalf("cancelled open returned %v", err)
	}
}
