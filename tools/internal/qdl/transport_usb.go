//go:build libusb && cgo && (linux || darwin || windows)

// SPDX-License-Identifier: BSD-3-Clause
// Copyright (c) 2016-2017, Linaro Ltd.
// Copyright (c) 2016, Bjorn Andersson <bjorn@kryo.se>
// Copyright (c) Qualcomm Technologies, Inc. and/or its subsidiaries.
// Go adaptation Copyright (c) 2026 the Diamond project and contributors.
// USB identity and ZLP behavior are adapted from qualcomm/qdl src/usb.c.

package qdl

/*
#cgo pkg-config: libusb-1.0
#include <libusb.h>

static void LIBUSB_CALL qdl_zlp_complete(struct libusb_transfer *transfer) {
	*(int *)transfer->user_data = 1;
}

static int qdl_submit_zlp(struct libusb_transfer *transfer, libusb_device_handle *handle,
                          unsigned char endpoint, int *done, unsigned int timeout) {
	libusb_fill_bulk_transfer(transfer, handle, endpoint, NULL, 0, qdl_zlp_complete, done, timeout);
	return libusb_submit_transfer(transfer);
}

static int qdl_poll_zlp(libusb_context *ctx, int *done, unsigned int ms) {
	struct timeval wait = { ms / 1000, (ms % 1000) * 1000 };
	return libusb_handle_events_timeout_completed(ctx, &wait, done);
}
*/
import "C"

import (
	"context"
	"encoding/binary"
	"fmt"
	"math"
	"runtime"
	"sort"
	"strconv"
	"strings"
	"sync"
	"sync/atomic"
	"time"
	"unicode/utf16"
	"unsafe"
)

const (
	usbTransferChunk    = 1024 * 1024
	usbReadMinimum      = 64 * 1024
	usbOperationTimeout = 30 * time.Second
	usbPollInterval     = 200 * time.Millisecond
)

type usbCandidate struct {
	info   DeviceInfo
	device *C.libusb_device
}

type usbTransport struct {
	ctx                   *C.libusb_context
	handle                *C.libusb_device_handle
	info                  DeviceInfo
	manualDetach          bool
	mu                    sync.Mutex
	closing               atomic.Bool
	readBuffer            []byte
	scratch               []byte
	bufferEndsTransfer    bool
	lastReadEndedTransfer bool
}

func USBAvailable() bool { return true }

// ListDevices reads descriptors only. It reports inaccessible EDL devices so
// that automatic selection cannot silently target the only accessible one.
func ListDevices(ctx context.Context) ([]DeviceInfo, error) {
	if err := ctx.Err(); err != nil {
		return nil, err
	}
	var session *C.libusb_context
	if rc := C.libusb_init(&session); rc != 0 {
		return nil, usbError("initialize libusb", rc)
	}
	defer C.libusb_exit(session)
	candidates, err := discoverUSB(ctx, session)
	defer releaseUSBCandidates(candidates)
	if err != nil {
		return nil, err
	}
	devices := make([]DeviceInfo, len(candidates))
	for i := range candidates {
		devices[i] = candidates[i].info
	}
	sort.Slice(devices, func(i, j int) bool { return devices[i].ID < devices[j].ID })
	return devices, nil
}

// OpenDevice selects exactly one EDL interface before detaching its driver.
// On Windows, the selected interface must already use WinUSB/libusbK; the
// Qualcomm QDLoader COM-port backend is not part of this Go implementation.
func OpenDevice(ctx context.Context, selector string) (Transport, error) {
	return openUSBDevice(ctx, selector, nil)
}

// OpenSelectedDevice rechecks the observed USB identity from the confirmation
// step in the same enumeration used to open the handle, before claiming it.
func OpenSelectedDevice(ctx context.Context, expected DeviceInfo) (Transport, error) {
	return openUSBDevice(ctx, expected.ID, &expected)
}

func openUSBDevice(ctx context.Context, selector string, expected *DeviceInfo) (Transport, error) {
	if err := ctx.Err(); err != nil {
		return nil, err
	}
	var session *C.libusb_context
	if rc := C.libusb_init(&session); rc != 0 {
		return nil, usbError("initialize libusb", rc)
	}
	owned := false
	defer func() {
		if !owned {
			C.libusb_exit(session)
		}
	}()
	candidates, err := discoverUSB(ctx, session)
	defer releaseUSBCandidates(candidates)
	if err != nil {
		return nil, err
	}
	devices := make([]DeviceInfo, len(candidates))
	for i := range candidates {
		devices[i] = candidates[i].info
	}
	selected, err := SelectDevice(devices, selector)
	if err != nil {
		return nil, err
	}
	if expected != nil {
		if err := verifyDeviceIdentity(*expected, selected); err != nil {
			return nil, err
		}
	}
	if err := ctx.Err(); err != nil {
		return nil, err
	}
	var device *C.libusb_device
	for _, candidate := range candidates {
		if candidate.info.ID == selected.ID {
			device = candidate.device
			break
		}
	}
	if device == nil {
		return nil, ErrDeviceNotFound
	}
	var handle *C.libusb_device_handle
	if rc := C.libusb_open(device, &handle); rc != 0 {
		return nil, usbError("open "+selected.ID, rc)
	}
	keepHandle := false
	defer func() {
		if !keepHandle {
			C.libusb_close(handle)
		}
	}()
	var active C.int
	if rc := C.libusb_get_configuration(handle, &active); rc != 0 {
		return nil, usbError("read USB configuration", rc)
	}
	// Setting an already active configuration can reset the Sahara endpoint.
	// Only configure a genuinely unconfigured device; a changed nonzero
	// configuration means the device changed mode during enumeration.
	if active == 0 {
		if rc := C.libusb_set_configuration(handle, C.int(selected.Configuration)); rc != 0 {
			return nil, usbError("set EDL USB configuration", rc)
		}
	} else if int(active) != selected.Configuration {
		return nil, fmt.Errorf("%s changed USB configuration during enumeration; detect it again", selected.ID)
	}
	manualDetach := false
	autoDetach := C.libusb_set_auto_detach_kernel_driver(handle, 1)
	if autoDetach != 0 && C.libusb_kernel_driver_active(handle, C.int(selected.Interface)) == 1 {
		if rc := C.libusb_detach_kernel_driver(handle, C.int(selected.Interface)); rc != 0 {
			return nil, usbError("detach EDL USB interface driver", rc)
		}
		manualDetach = true
	}
	claimed := false
	defer func() {
		if !keepHandle {
			if claimed {
				C.libusb_release_interface(handle, C.int(selected.Interface))
			}
			if manualDetach {
				C.libusb_attach_kernel_driver(handle, C.int(selected.Interface))
			}
		}
	}()
	if rc := C.libusb_claim_interface(handle, C.int(selected.Interface)); rc != 0 {
		return nil, usbError("claim EDL USB interface", rc)
	}
	claimed = true
	if selected.AltSetting != 0 {
		if rc := C.libusb_set_interface_alt_setting(handle, C.int(selected.Interface), C.int(selected.AltSetting)); rc != 0 {
			return nil, usbError("select EDL alternate setting", rc)
		}
	}
	if err := ctx.Err(); err != nil {
		return nil, err
	}
	keepHandle, owned = true, true
	return &usbTransport{ctx: session, handle: handle, info: selected, manualDetach: manualDetach}, nil
}

func discoverUSB(ctx context.Context, session *C.libusb_context) ([]usbCandidate, error) {
	var list **C.libusb_device
	n := C.libusb_get_device_list(session, &list)
	if n < 0 {
		return nil, usbError("enumerate USB devices", C.int(n))
	}
	defer C.libusb_free_device_list(list, 1)
	var candidates []usbCandidate
	for _, device := range unsafe.Slice(list, int(n)) {
		if err := ctx.Err(); err != nil {
			return candidates, err
		}
		var desc C.struct_libusb_device_descriptor
		if C.libusb_get_device_descriptor(device, &desc) != 0 || uint16(desc.idVendor) != 0x05c6 {
			continue
		}
		var config *C.struct_libusb_config_descriptor
		if C.libusb_get_active_config_descriptor(device, &config) != 0 {
			if C.libusb_get_config_descriptor(device, 0, &config) != 0 {
				continue
			}
		}
		var infos []DeviceInfo
		for _, iface := range unsafe.Slice(config._interface, int(config.bNumInterfaces)) {
			for _, alt := range unsafe.Slice(iface.altsetting, int(iface.num_altsetting)) {
				var endpoints []usbEndpointDescriptor
				for _, ep := range unsafe.Slice(alt.endpoint, int(alt.bNumEndpoints)) {
					endpoints = append(endpoints, usbEndpointDescriptor{uint8(ep.bEndpointAddress), uint8(ep.bmAttributes), uint16(ep.wMaxPacketSize)})
				}
				in, out, inSize, outSize, ok := matchEDLInterface(uint16(desc.idVendor), uint8(alt.bInterfaceClass), uint8(alt.bInterfaceSubClass), uint8(alt.bInterfaceProtocol), endpoints)
				if !ok {
					continue
				}
				bus, address := uint8(C.libusb_get_bus_number(device)), uint8(C.libusb_get_device_address(device))
				infos = append(infos, DeviceInfo{
					ID:       fmt.Sprintf("usb:%03d:%03d:%d", bus, address, int(alt.bInterfaceNumber)),
					VendorID: uint16(desc.idVendor), ProductID: uint16(desc.idProduct),
					Bus: bus, Address: address, Interface: int(alt.bInterfaceNumber),
					AltSetting: int(alt.bAlternateSetting), Configuration: int(config.bConfigurationValue),
					InEndpoint: in, OutEndpoint: out, InMaxPacketSize: inSize, OutMaxPacketSize: outSize,
					PortPath: usbPortPath(device, bus),
				})
				// Alternate settings are mutually exclusive views of one
				// interface, not additional connected devices.
				break
			}
		}
		C.libusb_free_config_descriptor(config)
		if len(infos) == 0 {
			continue
		}
		var serial, accessError string
		var handle *C.libusb_device_handle
		if rc := C.libusb_open(device, &handle); rc != 0 {
			accessError = C.GoString(C.libusb_error_name(rc))
		} else {
			language := usbStringLanguage(ctx, handle)
			product := usbReadString(ctx, handle, uint8(desc.iProduct), language)
			fallback := usbReadString(ctx, handle, uint8(desc.iSerialNumber), language)
			serial = serialFromProduct(product, fallback)
			C.libusb_close(handle)
		}
		for _, info := range infos {
			info.Serial, info.AccessError = serial, accessError
			candidates = append(candidates, usbCandidate{info, C.libusb_ref_device(device)})
		}
	}
	return candidates, ctx.Err()
}

func releaseUSBCandidates(candidates []usbCandidate) {
	for _, candidate := range candidates {
		C.libusb_unref_device(candidate.device)
	}
}

func usbPortPath(device *C.libusb_device, bus uint8) string {
	var ports [8]C.uint8_t
	n := C.libusb_get_port_numbers(device, &ports[0], C.int(len(ports)))
	if n <= 0 {
		return ""
	}
	numbers := make([]string, int(n))
	for i := range numbers {
		numbers[i] = strconv.Itoa(int(ports[i]))
	}
	return fmt.Sprintf("%03d-%s", bus, strings.Join(numbers, "."))
}

// Use explicit short control-transfer timeouts rather than libusb's string
// convenience function, so a broken string descriptor cannot stall detection.
func usbStringDescriptor(ctx context.Context, handle *C.libusb_device_handle, index uint8, language uint16) []byte {
	ms, err := usbPollMillis(ctx)
	if err != nil {
		return nil
	}
	buffer := make([]byte, 255)
	n := int(C.libusb_control_transfer(handle, 0x80, 6, C.uint16_t(0x0300|uint16(index)), C.uint16_t(language), (*C.uchar)(unsafe.Pointer(&buffer[0])), C.uint16_t(len(buffer)), ms))
	if n < 2 || buffer[1] != 3 {
		return nil
	}
	if int(buffer[0]) < n {
		n = int(buffer[0])
	}
	if n < 2 || n%2 != 0 {
		return nil
	}
	return buffer[:n]
}

func usbStringLanguage(ctx context.Context, handle *C.libusb_device_handle) uint16 {
	data := usbStringDescriptor(ctx, handle, 0, 0)
	if len(data) >= 4 {
		return binary.LittleEndian.Uint16(data[2:4])
	}
	return 0x0409
}

func usbReadString(ctx context.Context, handle *C.libusb_device_handle, index uint8, language uint16) string {
	if index == 0 {
		return ""
	}
	data := usbStringDescriptor(ctx, handle, index, language)
	if len(data) < 2 {
		return ""
	}
	words := make([]uint16, (len(data)-2)/2)
	for i := range words {
		words[i] = binary.LittleEndian.Uint16(data[2+i*2 : 4+i*2])
	}
	return string(utf16.Decode(words))
}

func usbPollMillis(ctx context.Context) (C.uint, error) {
	ms, err := usbTimeoutMillis(ctx)
	return C.uint(min(ms, uint32(usbPollInterval/time.Millisecond))), err
}

func usbTimeoutMillis(ctx context.Context) (uint32, error) {
	if err := ctx.Err(); err != nil {
		return 0, err
	}
	duration := usbOperationTimeout
	if deadline, ok := ctx.Deadline(); ok {
		duration = time.Until(deadline)
		if duration <= 0 {
			return 0, context.DeadlineExceeded
		}
		duration = min(duration, math.MaxUint32*time.Millisecond)
	}
	// Round up: libusb interprets a zero timeout as an unlimited wait.
	return uint32((duration + time.Millisecond - 1) / time.Millisecond), nil
}

func operationContext(ctx context.Context) (context.Context, context.CancelFunc) {
	if _, ok := ctx.Deadline(); ok {
		return context.WithCancel(ctx)
	}
	return context.WithTimeout(ctx, usbOperationTimeout)
}

func (p *usbTransport) Read(ctx context.Context, output []byte) (int, error) {
	ctx, cancel := operationContext(ctx)
	defer cancel()
	p.mu.Lock()
	defer p.mu.Unlock()
	p.lastReadEndedTransfer = false
	if p.closing.Load() {
		return 0, ErrTransportClosed
	}
	if err := ctx.Err(); err != nil {
		return 0, err
	}
	if len(output) == 0 {
		return 0, nil
	}
	if len(p.readBuffer) > 0 {
		n := copy(output, p.readBuffer)
		p.readBuffer = p.readBuffer[n:]
		p.lastReadEndedTransfer = len(p.readBuffer) == 0 && p.bufferEndsTransfer
		return n, nil
	}
	size := len(output)
	if size < usbReadMinimum {
		size = usbReadMinimum
	}
	if size > usbTransferChunk {
		size = usbTransferChunk
	}
	packet := int(p.info.InMaxPacketSize)
	size = ((size + packet - 1) / packet) * packet
	if cap(p.scratch) < size {
		p.scratch = make([]byte, size)
	}
	buffer := p.scratch[:size]
	for {
		if p.closing.Load() {
			return 0, ErrTransportClosed
		}
		ms, err := usbPollMillis(ctx)
		if err != nil {
			return 0, err
		}
		var actual C.int
		rc := C.libusb_bulk_transfer(p.handle, C.uchar(p.info.InEndpoint), (*C.uchar)(unsafe.Pointer(&buffer[0])), C.int(len(buffer)), &actual, ms)
		n := int(actual)
		if n < 0 || n > len(buffer) {
			return 0, fmt.Errorf("libusb returned an invalid read length %d", n)
		}
		if n > 0 {
			copied := copy(output, buffer[:n])
			p.readBuffer = buffer[copied:n]
			// A full host buffer does not prove the target ended its
			// transfer. A short successful read does; timeout data does not.
			p.bufferEndsTransfer = rc == 0 && n < len(buffer)
			p.lastReadEndedTransfer = copied == n && p.bufferEndsTransfer
			if rc != 0 && rc != C.LIBUSB_ERROR_TIMEOUT {
				return copied, usbError("read EDL bulk endpoint", rc)
			}
			return copied, nil
		}
		if rc != 0 && rc != C.LIBUSB_ERROR_TIMEOUT {
			return 0, usbError("read EDL bulk endpoint", rc)
		}
		// Empty successful transfers are the target's optional terminating
		// ZLP. Consume them using a real IN request, never a zero-byte read.
	}
}

func (p *usbTransport) LastReadEndedTransfer() bool {
	p.mu.Lock()
	defer p.mu.Unlock()
	return p.lastReadEndedTransfer
}

func (p *usbTransport) Write(ctx context.Context, data []byte) (int, error) {
	ctx, cancel := operationContext(ctx)
	defer cancel()
	p.mu.Lock()
	defer p.mu.Unlock()
	if p.closing.Load() {
		return 0, ErrTransportClosed
	}
	if err := ctx.Err(); err != nil {
		return 0, err
	}
	if len(data) == 0 {
		return 0, nil
	}
	written := 0
	for written < len(data) {
		if p.closing.Load() {
			return written, ErrTransportClosed
		}
		ms, err := usbPollMillis(ctx)
		if err != nil {
			return written, err
		}
		size := len(data) - written
		if size > usbTransferChunk {
			size = usbTransferChunk
		}
		var actual C.int
		rc := C.libusb_bulk_transfer(p.handle, C.uchar(p.info.OutEndpoint), (*C.uchar)(unsafe.Pointer(&data[written])), C.int(size), &actual, ms)
		n := int(actual)
		if n < 0 || n > size {
			return written, fmt.Errorf("libusb returned an invalid write length %d", n)
		}
		written += n
		if rc != 0 && rc != C.LIBUSB_ERROR_TIMEOUT {
			return written, usbError("write EDL bulk endpoint", rc)
		}
		// Never resend bytes already transferred on a timeout. The remaining
		// tail is retried under the same operation deadline.
	}
	if len(data)%int(p.info.OutMaxPacketSize) == 0 {
		// Core config uses ZlpAwareHost=1, matching qdl's default. Only the
		// original logical Write gets a ZLP; internal chunks do not.
		if err := p.writeZLP(ctx); err != nil {
			return written, fmt.Errorf("terminate EDL transfer with ZLP: %w", err)
		}
	}
	return written, nil
}

// A zero-length transfer has no partial byte count to tell us whether it
// arrived. Submit it once with the remaining write deadline and poll for
// completion without reissuing it while the programmer is busy.
func (p *usbTransport) writeZLP(ctx context.Context) error {
	transfer := C.libusb_alloc_transfer(0)
	if transfer == nil {
		return usbError("allocate transfer", C.LIBUSB_ERROR_NO_MEM)
	}
	var done C.int
	var pin runtime.Pinner
	pin.Pin(&done)
	defer pin.Unpin()
	defer C.libusb_free_transfer(transfer)
	submit := func(ms uint32) error {
		if rc := C.qdl_submit_zlp(transfer, p.handle, C.uchar(p.info.OutEndpoint), &done, C.uint(ms)); rc != 0 {
			return usbError("submit transfer", rc)
		}
		return nil
	}
	poll := func() (bool, error) {
		rc := C.qdl_poll_zlp(p.ctx, &done, C.uint(usbPollInterval/time.Millisecond))
		if rc != 0 && rc != C.LIBUSB_ERROR_INTERRUPTED {
			return done != 0, usbError("handle USB events", rc)
		}
		return done != 0, nil
	}
	cancel := func() { C.libusb_cancel_transfer(transfer) }
	if err := p.sendZLP(ctx, submit, poll, cancel); err != nil {
		return err
	}
	switch transfer.status {
	case C.LIBUSB_TRANSFER_COMPLETED:
		return nil
	case C.LIBUSB_TRANSFER_TIMED_OUT:
		return context.DeadlineExceeded
	case C.LIBUSB_TRANSFER_NO_DEVICE:
		return usbError("transfer", C.LIBUSB_ERROR_NO_DEVICE)
	case C.LIBUSB_TRANSFER_STALL:
		return usbError("transfer", C.LIBUSB_ERROR_PIPE)
	default:
		return fmt.Errorf("USB transfer failed (status %d)", transfer.status)
	}
}

// Write owns this libusb context under p.mu. Even after cancellation, keep
// processing events until the callback releases the transfer and its flag.
func (p *usbTransport) sendZLP(ctx context.Context, submit func(uint32) error, poll func() (bool, error), cancel func()) error {
	if p.closing.Load() {
		return ErrTransportClosed
	}
	ms, err := usbTimeoutMillis(ctx)
	if err != nil {
		return err
	}
	if err := submit(ms); err != nil {
		return err
	}
	var stopped error
	for {
		done, err := poll()
		if stopped == nil {
			switch {
			case ctx.Err() != nil:
				stopped = ctx.Err()
			case p.closing.Load():
				stopped = ErrTransportClosed
			default:
				stopped = err
			}
			if stopped != nil && !done {
				cancel()
			}
		}
		if done {
			return stopped
		}
	}
}

func (p *usbTransport) Close() error {
	p.closing.Store(true)
	p.mu.Lock()
	defer p.mu.Unlock()
	if p.handle == nil {
		return nil
	}
	rc := C.libusb_release_interface(p.handle, C.int(p.info.Interface))
	if p.manualDetach {
		C.libusb_attach_kernel_driver(p.handle, C.int(p.info.Interface))
	}
	C.libusb_close(p.handle)
	C.libusb_exit(p.ctx)
	p.handle, p.ctx = nil, nil
	p.readBuffer, p.scratch = nil, nil
	if rc != 0 && rc != C.LIBUSB_ERROR_NO_DEVICE {
		return usbError("release EDL USB interface", rc)
	}
	return nil
}

func usbError(operation string, code C.int) error {
	name := C.GoString(C.libusb_error_name(code))
	if code == C.LIBUSB_ERROR_NO_DEVICE {
		return fmt.Errorf("%s: %s: %w", operation, name, ErrDeviceNotFound)
	}
	if code == C.LIBUSB_ERROR_ACCESS || code == C.LIBUSB_ERROR_BUSY || code == C.LIBUSB_ERROR_NOT_SUPPORTED {
		return fmt.Errorf("%s: %s (check USB permissions, close other flash tools; Windows requires a WinUSB/libusbK driver for this interface)", operation, name)
	}
	return fmt.Errorf("%s: %s", operation, name)
}
