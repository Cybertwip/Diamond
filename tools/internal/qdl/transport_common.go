// SPDX-License-Identifier: BSD-3-Clause
// Copyright (c) 2016-2017, Linaro Ltd.
// Copyright (c) 2016, Bjorn Andersson <bjorn@kryo.se>
// Copyright (c) Qualcomm Technologies, Inc. and/or its subsidiaries.
// Go adaptation Copyright (c) 2026 the Diamond project and contributors.

package qdl

import (
	"context"
	"errors"
	"fmt"
	"strings"
)

// Transport carries the Sahara and Firehose byte streams. Implementations must
// honor context cancellation and preserve partial transfers. A USB implementation
// must buffer packets so that a small protocol read cannot cause USB overflow.
type Transport interface {
	Read(context.Context, []byte) (int, error)
	Write(context.Context, []byte) (int, error)
	Close() error
}

// TransferBoundary is implemented by packet-preserving USB transports. It
// distinguishes XML framing trailers at the end of an ACK transfer from real
// raw sector bytes that happen to begin with whitespace or NUL. A generic byte
// stream must not implement this unless it can establish the actual boundary.
type TransferBoundary interface {
	LastReadEndedTransfer() bool
}

var (
	ErrUSBUnavailable  = errors.New("Qualcomm USB support is not built: install libusb and build with CGO_ENABLED=1 go build -tags libusb")
	ErrDeviceNotFound  = errors.New("no matching Qualcomm EDL USB interface found")
	ErrMultipleDevices = errors.New("multiple Qualcomm EDL interfaces match; select one by its printed USB ID or unique serial")
	ErrTransportClosed = errors.New("Qualcomm USB transport is closed")
	ErrDeviceChanged   = errors.New("selected Qualcomm EDL identity changed; detect and confirm the device again")
)

// DeviceInfo describes an EDL interface, not every device with Qualcomm's VID.
// ID uses the current bus, address and interface. It is unambiguous for this USB
// enumeration; it can change after unplugging or rebooting. PortPath describes
// the physical USB topology and Serial is preferred for repeated connections.
// AccessError is set when descriptors were visible but opening the device was
// denied. Listing never claims an interface or changes a USB configuration.
type DeviceInfo struct {
	ID               string `json:"id"`
	Serial           string `json:"serial,omitempty"`
	VendorID         uint16 `json:"vendor_id"`
	ProductID        uint16 `json:"product_id"`
	Bus              uint8  `json:"bus"`
	Address          uint8  `json:"address"`
	Interface        int    `json:"interface"`
	AltSetting       int    `json:"alt_setting"`
	Configuration    int    `json:"configuration"`
	InEndpoint       uint8  `json:"in_endpoint"`
	OutEndpoint      uint8  `json:"out_endpoint"`
	InMaxPacketSize  uint16 `json:"in_max_packet_size"`
	OutMaxPacketSize uint16 `json:"out_max_packet_size"`
	PortPath         string `json:"port_path,omitempty"`
	AccessError      string `json:"access_error,omitempty"`
}

func (d DeviceInfo) String() string {
	text := fmt.Sprintf("%s %04x:%04x interface=%d bulk-in=0x%02x bulk-out=0x%02x", d.ID, d.VendorID, d.ProductID, d.Interface, d.InEndpoint, d.OutEndpoint)
	if d.Serial != "" {
		text += fmt.Sprintf(" serial=%q", d.Serial)
	}
	if d.AccessError != "" {
		text += fmt.Sprintf(" access=%q", d.AccessError)
	}
	return text
}

// SelectDevice resolves a selector before any interface is claimed. In
// particular, an inaccessible second device still makes "auto" ambiguous.
func SelectDevice(devices []DeviceInfo, selector string) (DeviceInfo, error) {
	selector = strings.TrimSpace(selector)
	auto := selector == "" || strings.EqualFold(selector, "auto")
	var matches []DeviceInfo
	for _, dev := range devices {
		if auto || strings.EqualFold(selector, dev.ID) || (dev.Serial != "" && strings.EqualFold(selector, dev.Serial)) {
			matches = append(matches, dev)
		}
	}
	if len(matches) == 0 {
		if auto {
			return DeviceInfo{}, ErrDeviceNotFound
		}
		return DeviceInfo{}, fmt.Errorf("%w for selector %q", ErrDeviceNotFound, selector)
	}
	if len(matches) > 1 {
		ids := make([]string, len(matches))
		for i := range matches {
			ids[i] = matches[i].ID
		}
		return DeviceInfo{}, fmt.Errorf("%w: %s", ErrMultipleDevices, strings.Join(ids, ", "))
	}
	return matches[0], nil
}

func verifyDeviceIdentity(expected, observed DeviceInfo) error {
	if expected.ID != observed.ID || expected.VendorID != observed.VendorID ||
		expected.ProductID != observed.ProductID || expected.Bus != observed.Bus ||
		expected.Address != observed.Address || expected.Interface != observed.Interface ||
		expected.AltSetting != observed.AltSetting || expected.Configuration != observed.Configuration ||
		expected.InEndpoint != observed.InEndpoint || expected.OutEndpoint != observed.OutEndpoint ||
		expected.InMaxPacketSize != observed.InMaxPacketSize || expected.OutMaxPacketSize != observed.OutMaxPacketSize ||
		expected.PortPath != observed.PortPath || !strings.EqualFold(expected.Serial, observed.Serial) {
		return fmt.Errorf("%w (expected %s, observed %s)", ErrDeviceChanged, expected.String(), observed.String())
	}
	return nil
}

type usbEndpointDescriptor struct {
	address       uint8
	attributes    uint8
	maxPacketSize uint16
}

// The interface identity follows qdl src/usb.c at
// 0dfd7f490581d9b9a1e794dd53c9e8dc55b4a731. A PID alone is insufficient:
// Qualcomm also exposes diagnostic and network functions with the same VID.
func matchEDLInterface(vid uint16, class, subclass, protocol uint8, endpoints []usbEndpointDescriptor) (in, out uint8, inSize, outSize uint16, ok bool) {
	if vid != 0x05c6 || class != 0xff || subclass != 0xff {
		return
	}
	if protocol != 0xff && protocol != 0x10 && protocol != 0x11 && protocol != 0x13 {
		return
	}
	for _, ep := range endpoints {
		if ep.attributes&3 != 2 {
			continue
		}
		size := ep.maxPacketSize & 0x07ff
		if size == 0 || size > 1024 || ep.address&0x0f == 0 {
			return 0, 0, 0, 0, false
		}
		if ep.address&0x80 != 0 {
			if in != 0 {
				return 0, 0, 0, 0, false
			}
			in, inSize = ep.address, size
		} else {
			if out != 0 {
				return 0, 0, 0, 0, false
			}
			out, outSize = ep.address, size
		}
	}
	ok = in != 0 && out != 0
	return
}

func serialFromProduct(product, fallback string) string {
	if i := strings.Index(product, "_SN:"); i >= 0 {
		s := product[i+4:]
		if j := strings.IndexAny(s, " _\t\r\n\x00"); j >= 0 {
			s = s[:j]
		}
		if s != "" {
			return s
		}
	}
	return strings.TrimSpace(strings.TrimRight(fallback, "\x00"))
}
