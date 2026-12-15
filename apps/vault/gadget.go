// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package main

import (
	"errors"
	"os"
	"path/filepath"
	"strings"
)

// Linux f_hid, FIDO application page (0xf1d0), no report IDs.
var descriptor = []byte{
	0x06, 0xd0, 0xf1, 0x09, 1, 0xa1, 1,
	0x09, 0x20, 0x15, 0, 0x26, 0xff, 0, 0x75, 8, 0x95, 64, 0x81, 2,
	0x09, 0x21, 0x15, 0, 0x26, 0xff, 0, 0x75, 8, 0x95, 64, 0x91, 2, 0xc0,
}

const fn = "/functions/hid.vault"
const cfg = "/configs/c.1"
const link = cfg + "/hid.vault"

func unbind() error {
	if _, e := os.Lstat(gadget); os.IsNotExist(e) {
		return nil
	}
	if state(gadget+"/UDC") != "" {
		if e := os.WriteFile(gadget+"/UDC", []byte("\n"), 0600); e != nil {
			return e
		}
	}
	for _, part := range []string{otpLink, otpFn, link, fn, cfg, "/strings/0x409", ""} {
		if e := os.Remove(gadget + part); e != nil && !os.IsNotExist(e) {
			return e
		}
	}
	return nil
}

// Called only by the board's USB owner. Never unbind another personality.
// 1209:0004 is the pid.codes PRIVATE TEST ID. Replace before redistribution.
func bind(udc string) (result error) {
	if udc == "" || strings.HasPrefix(udc, ".") || filepath.Base(udc) != udc || state(ready) != "1" {
		return storage
	}
	if fi, e := os.Stat("/sys/class/udc/" + udc); e != nil || !fi.IsDir() {
		return storage
	}
	if e := ensureConfigFS(); e != nil {
		return e
	}
	if state(gadget+"/UDC") == udc {
		return nil
	}
	if paths, e := filepath.Glob("/sys/kernel/config/usb_gadget/*/functions/hid.*"); e != nil || len(paths) != 0 {
		return errors.New("another HID function is reserved")
	}
	if e := os.Mkdir(gadget, 0700); e != nil {
		return e
	}
	defer func() {
		if result != nil {
			_ = unbind()
		}
	}()
	for _, part := range []string{"/strings/0x409", cfg, fn} {
		if e := os.Mkdir(gadget+part, 0700); e != nil {
			return e
		}
	}
	for _, p := range [][2]string{
		{"/idVendor", "0x1209"}, {"/idProduct", "0x0004"},
		{"/strings/0x409/manufacturer", "Diamond"}, {"/strings/0x409/product", "Diamond Vault (test)"},
		{cfg + "/MaxPower", "500"}, {fn + "/protocol", "0"}, {fn + "/subclass", "0"}, {fn + "/report_length", "64"},
	} {
		if e := os.WriteFile(gadget+p[0], []byte(p[1]), 0600); e != nil {
			return e
		}
	}
	if e := os.WriteFile(gadget+fn+"/report_desc", descriptor, 0600); e != nil {
		return e
	}
	if e := os.Symlink(gadget+fn, gadget+link); e != nil {
		return e
	}
	// If the controller has only one spare interrupt endpoint, preserve FIDO.
	if addOTP() == nil && os.WriteFile(gadget+"/UDC", []byte(udc), 0600) == nil {
		return nil
	}
	_ = os.Remove(gadget + otpLink)
	_ = os.Remove(gadget + otpFn)
	return os.WriteFile(gadget+"/UDC", []byte(udc), 0600)
}
