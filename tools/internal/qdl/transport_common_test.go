// SPDX-License-Identifier: BSD-3-Clause
// Copyright (c) 2026 the Diamond project and contributors.

package qdl

import (
	"errors"
	"testing"
)

func TestUSBEDLIdentityRejectsOtherQualcommFunctions(t *testing.T) {
	eps := []usbEndpointDescriptor{{0x83, 2, 512}, {0x05, 2, 512}, {0x86, 3, 64}}
	for _, protocol := range []uint8{0xff, 0x10, 0x11, 0x13} {
		in, out, inSize, outSize, ok := matchEDLInterface(0x05c6, 0xff, 0xff, protocol, eps)
		if !ok || in != 0x83 || out != 0x05 || inSize != 512 || outSize != 512 {
			t.Fatalf("protocol 0x%x: actual endpoints were not preserved", protocol)
		}
	}
	for _, test := range []struct {
		name                      string
		vid                       uint16
		class, subclass, protocol uint8
	}{
		{"MediaTek", 0x0e8d, 0xff, 0xff, 0xff},
		{"CDC", 0x05c6, 0x02, 0x02, 0x01},
		{"diagnostics", 0x05c6, 0xff, 0xff, 0x30},
		{"other vendor function", 0x05c6, 0xff, 0x00, 0x10},
	} {
		t.Run(test.name, func(t *testing.T) {
			if _, _, _, _, ok := matchEDLInterface(test.vid, test.class, test.subclass, test.protocol, eps); ok {
				t.Fatal("non-EDL function was selected")
			}
		})
	}
}

func TestUSBEDLIdentityRequiresUnambiguousBulkEndpoints(t *testing.T) {
	for _, eps := range [][]usbEndpointDescriptor{
		{{0x81, 2, 512}},
		{{0x01, 2, 512}},
		{{0x81, 2, 0}, {0x01, 2, 512}},
		{{0x81, 2, 512}, {0x01, 2, 0}},
		{{0x80, 2, 512}, {0x01, 2, 512}},
		{{0x81, 2, 512}, {0x01, 3, 512}},
		{{0x81, 2, 512}, {0x82, 2, 512}, {0x01, 2, 512}},
		{{0x81, 2, 512}, {0x01, 2, 512}, {0x02, 2, 512}},
	} {
		if _, _, _, _, ok := matchEDLInterface(0x05c6, 0xff, 0xff, 0xff, eps); ok {
			t.Fatalf("malformed endpoint set accepted: %+v", eps)
		}
	}
}

func TestUSBSelectionDoesNotIgnoreInaccessibleSecondDevice(t *testing.T) {
	devices := []DeviceInfo{
		{ID: "usb:001:004:0", Serial: "ABCD"},
		{ID: "usb:001:005:0", AccessError: "LIBUSB_ERROR_ACCESS"},
	}
	for _, selector := range []string{"", "auto"} {
		if _, err := SelectDevice(devices, selector); !errors.Is(err, ErrMultipleDevices) {
			t.Fatalf("%q: wanted ambiguity, got %v", selector, err)
		}
	}
	for _, selector := range []string{"abcd", "usb:001:004:0"} {
		if selected, err := SelectDevice(devices, selector); err != nil || selected.ID != devices[0].ID {
			t.Fatalf("selection %q: %+v %v", selector, selected, err)
		}
	}
	if _, err := SelectDevice(devices, "unknown"); !errors.Is(err, ErrDeviceNotFound) {
		t.Fatalf("unknown selector: %v", err)
	}
	devices[1].Serial = devices[0].Serial
	if _, err := SelectDevice(devices, "abcd"); !errors.Is(err, ErrMultipleDevices) {
		t.Fatalf("duplicate serial must be ambiguous: %v", err)
	}
}

func TestUSBSerialUsesSaharaProductToken(t *testing.T) {
	for _, test := range []struct{ product, fallback, want string }{
		{"QUSB_BULK_SN:09ABCDEF", "other", "09ABCDEF"},
		{"QUSB_BULK_SN:09ABCDEF_0000", "other", "09ABCDEF"},
		{"QUSB_BULK_SN:09ABCDEF extra", "other", "09ABCDEF"},
		{"QUSB_BULK", " serial-1\x00", "serial-1"},
		{"QUSB_BULK_SN:", "fallback", "fallback"},
	} {
		if got := serialFromProduct(test.product, test.fallback); got != test.want {
			t.Fatalf("%q: got %q, want %q", test.product, got, test.want)
		}
	}
}
