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

// PC mode is unpaired. Only include public hardware information. In
// particular don't collect the debug status dump or query the USB
// controller while it is switching profiles.
func pcStatus() string {
	return "Diamond / Joinet J13\r\nUSB PC mode - read only\r\n" +
		"Kernel: " + field("/proc/sys/kernel/osrelease") + "\r\n" +
		"Display: " + field("/sys/class/graphics/fb0/virtual_size") + "\r\n" +
		"CPU: " + field("/sys/devices/system/cpu/online") + "\r\n"
}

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
	_, e = f.WriteString(value + "\n")
	return errors.Join(e, f.Close())
}

func (g *gadget) releasePC() error {
	if g.lun == "" {
		return nil
	}
	// The host can already have ejected the disk. Only unbind our own
	// image, after disabling the function and before unloading g_android.
	switch field(g.root + g.lun + "file") {
	case g.disk:
		if err := g.write(g.lun+"file", ""); err != nil {
			return err
		}
		if field(g.root+g.lun+"file") != "" {
			return errors.New("PC disk still attached")
		}
	case "":
	default:
		return errors.New("unexpected PC backing file")
	}
	g.lun = ""
	if err := os.Remove(g.disk); err != nil && !os.IsNotExist(err) {
		return err
	}
	return nil
}

func (g *gadget) bindPC() error {
	// The Q88 exports two LUNs, even without removable media. Never
	// publish a previous binding on either one. Leave the card slot empty.
	var lun string
	for _, parent := range []string{"f_mass_storage/", "../f_mass_storage/"} {
		for _, name := range []string{"lun0/", "lun/"} {
			if _, err := os.Stat(g.root + parent + name + "file"); err == nil {
				lun = parent + name
				break
			}
		}
		if lun != "" {
			card, err := os.ReadFile(g.root + parent + "lun1/file")
			if (err != nil && !os.IsNotExist(err)) || strings.TrimSpace(string(card)) != "" || field(g.root+lun+"file") != "" {
				return errors.New("PC storage is already in use")
			}
			break
		}
	}
	if lun == "" {
		return errors.New("no storage LUN")
	}
	if err := g.write(lun+"ro", "1"); err != nil {
		return err
	}
	if field(g.root+lun+"ro") != "1" {
		return errors.New("cannot protect PC disk")
	}
	if g.disk == "" {
		g.disk = pcFile
	}
	// Replace a stale temporary image without following links. Keep the
	// image independent of SD and the private apps and settings mount.
	if err := os.Remove(g.disk); err != nil && !os.IsNotExist(err) {
		return err
	}
	f, err := os.OpenFile(g.disk, os.O_WRONLY|os.O_CREATE|os.O_EXCL, 0600)
	if err != nil {
		return err
	}
	_, err = f.Write(diagnosticDisk(pcStatus()))
	if err = errors.Join(err, f.Close()); err != nil {
		os.Remove(g.disk)
		return err
	}
	g.lun = lun
	if err = g.write(lun+"file", g.disk); err != nil {
		return err
	}
	if field(g.root+lun+"file") != g.disk || field(g.root+lun+"ro") != "1" {
		return errors.New("PC status disk did not bind read-only")
	}
	return nil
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
	if wasEnabled && (mode != "charge" || g.lun != "") {
		time.Sleep(250 * time.Millisecond)
	}
	if err := g.releasePC(); err != nil {
		return err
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
		if err := g.bindPC(); err != nil {
			return err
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
	// Reset the device descriptor when changing classes. Let the host
	// select its driver from the interface descriptor (MSC or CDC ACM).
	for _, key := range []string{"bDeviceClass", "bDeviceSubClass", "bDeviceProtocol"} {
		if _, err := os.Stat(g.root + key); os.IsNotExist(err) {
			continue
		}
		if err := g.write(key, "0"); err != nil {
			return err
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
