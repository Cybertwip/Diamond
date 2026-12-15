// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package main

import (
	"encoding/binary"
	"errors"
	"fmt"
	"os"
	"strings"
	"time"
)

const android = "/sys/class/android_usb/android0/"
const usbRun = "/run/diamond-usb-"
const pcFile = "/run/j13-pc.img"

func usbRequest(token, line string) (string, error) {
	parts := strings.Fields(line)
	if len(parts) != 2 || token == "" || parts[0] != token {
		return "", errors.New("USB attachment changed")
	}
	switch parts[1] {
	case "pc", "debug", "standard", "charge", "vault", "hid":
		return parts[1], nil
	case "gip":
		return "", errors.New("J13 supports the HID gamepad protocol only")
	default:
		return "", errors.New("Unsupported USB mode")
	}
}

// A small fresh FAT16 volume for exporting hardware status. Never expose
// a partition, mount a host-controlled filesystem, or copy private state.
func diagnosticDisk(report string) []byte {
	const sectors = 8192
	const root = 1 + 2*32
	const start = root + 2
	b := make([]byte, 512*sectors)
	put := func(offset, n int) { binary.LittleEndian.PutUint16(b[offset:], uint16(n)) }
	copy(b, "\xeb\x3c\x90MSDOS5.0")
	put(11, 512)
	b[13] = 1
	put(14, 1)
	b[16] = 2
	put(17, 32)
	put(19, sectors)
	b[21] = 0xf8
	put(22, 32)
	put(24, 32)
	put(26, 64)
	b[36] = 128
	b[38] = 0x29
	copy(b[39:], "J13DDIAMOND J13FAT16   ")
	put(510, 0xaa55)
	if len(report) > 65536 {
		report = report[:65536]
	}
	for _, fat := range []int{512, 33 * 512} {
		put(fat, 0xfff8)
		put(fat+2, 0xffff)
		for i := 0; i*512 < len(report); i++ {
			next := i + 3
			if (i+1)*512 >= len(report) {
				next = 0xffff
			}
			put(fat+4+2*i, next)
		}
	}
	offset := root * 512
	copy(b[offset:], "DIAMOND J13")
	b[offset+11] = 8
	offset += 32
	copy(b[offset:], "STATUS  TXT")
	b[offset+11] = 0x21
	put(offset+24, 0x5821)
	put(offset+26, 2)
	binary.LittleEndian.PutUint32(b[offset+28:], uint32(len(report)))
	copy(b[start*512:], report)
	return b
}

type gadget struct{ root, lun, disk string }

func (g *gadget) write(name, value string) error {
	f, e := os.OpenFile(g.root+name, os.O_WRONLY|os.O_TRUNC, 0)
	if e != nil {
		return e
	}
	defer f.Close()
	_, e = f.WriteString(value + "\n")
	return e
}
func (g *gadget) configure(mode string) error {
	// The host must see a real detach before reading the new function
	// and product string (the debug client matches Diamond-J13-Debug).
	wasEnabled := field(g.root+"enable") == "1"
	if err := g.write("enable", "0"); err != nil {
		return err
	}
	if field(g.root+"enable") != "0" {
		return errors.New("USB function did not stop")
	}
	if wasEnabled && mode != "charge" {
		time.Sleep(250 * time.Millisecond)
	}
	if g.lun != "" {
		if err := g.write(g.lun+"file", ""); err != nil {
			return err
		}
		g.lun = ""
		os.Remove(g.disk)
	}
	if mode == "charge" {
		return nil
	}
	function, product, vid, pid := "acm", "Diamond-J13", "1209", "0004"
	if mode == "debug" {
		product = "Diamond-J13-Debug"
	}
	if mode == "pc" {
		function, product, vid, pid = "mass_storage", "Diamond-J13-PC", "10d6", "fffe"
		// Android 3.4 exposes f_* either as a child of android0 or as
		// another entry in /sys/class/android_usb. Never select lun1.
		for _, lun := range []string{"f_mass_storage/lun0/", "f_mass_storage/lun/", "../f_mass_storage/lun0/", "../f_mass_storage/lun/"} {
			if _, e := os.Stat(g.root + lun + "file"); e == nil {
				g.lun = lun
				break
			}
		}
		if g.lun == "" {
			return errors.New("No storage LUN")
		}
		if g.disk == "" {
			g.disk = pcFile
		}
		if e := os.WriteFile(g.disk, diagnosticDisk(diagnostics("status")), 0600); e != nil {
			return e
		}
		if e := g.write(g.lun+"ro", "1"); e != nil {
			return e
		}
		if field(g.root+g.lun+"ro") != "1" {
			return errors.New("Cannot protect PC disk")
		}
		if e := g.write(g.lun+"file", g.disk); e != nil {
			return e
		}
		if field(g.root+g.lun+"file") != g.disk || field(g.root+g.lun+"ro") != "1" {
			return errors.New("PC status disk did not bind read-only")
		}
	} else {
		for _, name := range []string{"f_acm/instances", "../f_acm/instances"} {
			if _, err := os.Stat(g.root + name); err == nil {
				if err := g.write(name, "1"); err != nil {
					return err
				}
				if field(g.root+name) != "1" {
					return errors.New("USB serial function is unavailable")
				}
				break
			}
		}
	}
	for _, item := range [][2]string{{"idVendor", vid}, {"idProduct", pid}, {"iProduct", product}, {"functions", function}} {
		if err := g.write(item[0], item[1]); err != nil {
			return err
		}
	}
	if field(g.root+"functions") != function {
		return fmt.Errorf("kernel did not select %s", function)
	}
	if err := g.write("enable", "1"); err != nil {
		return err
	}
	if field(g.root+"enable") != "1" {
		return errors.New("USB function disabled")
	}
	return nil
}

func gamepadSample(input [14]byte, age time.Duration) [14]byte {
	// A replacement can arrive just after the tick was sampled.
	if age < -time.Second || age > time.Second {
		return [14]byte{}
	}
	return input
}
