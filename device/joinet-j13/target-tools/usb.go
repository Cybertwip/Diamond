// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package main

import (
	"errors"
	"fmt"
	"os"
	"strings"
	"syscall"
	"time"
)

const android = "/sys/class/android_usb/android0/"
const usbRun = "/run/diamond-usb-"

// A writable FAT mount in the Windows namespace and a USB block export
// must never overlap. Keep the lock through LUN removal and any retry.
func exclusivePublicShare(path string, share func(sdCard, bool) error) func(sdCard, bool) error {
	var writer *os.File
	return func(image sdCard, on bool) error {
		if !on {
			if err := share(image, false); err != nil {
				return err
			}
			if writer != nil {
				writer.Close()
				writer = nil
			}
			return nil
		}
		if writer != nil {
			return errors.New("SD card already shared")
		}
		f, err := os.OpenFile(path, os.O_CREATE|os.O_RDWR|syscall.O_NOFOLLOW, 0600)
		if err != nil {
			return err
		}
		if err := syscall.Flock(int(f.Fd()), syscall.LOCK_EX|syscall.LOCK_NB); err != nil {
			f.Close()
			if errors.Is(err, syscall.EWOULDBLOCK) {
				return errors.New("Close Windows before sharing the SD card")
			}
			return err
		}
		if err := share(image, true); err != nil {
			f.Close()
			return err
		}
		writer = f
		return nil
	}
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

type gadget struct {
	root, lun, disk string
	probe           func() sdCard
	share           func(sdCard, bool) error
	card            sdCard
}

func (g *gadget) canShare() bool {
	return g.probe != nil && g.card.path != "" && g.probe() == g.card
}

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
	// The host may have ejected the card, or mdev may already have
	// removed its node. Only release our own binding after USB stops.
	switch field(g.root + g.lun + "file") {
	case g.disk, g.disk + " (deleted)":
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
	if err := g.share(sdCard{}, false); err != nil {
		return err
	}
	g.lun, g.disk = "", ""
	return nil
}

func (g *gadget) bindPC() error {
	// The Q88 exports two LUNs, even without removable media. Never
	// publish a previous binding on either one. Use only the first LUN.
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
	if err := g.write(lun+"ro", "0"); err != nil {
		return err
	}
	if field(g.root+lun+"ro") != "0" || g.share == nil {
		return errors.New("PC transfers are unavailable")
	}
	if !g.canShare() {
		return errors.New("SD card unavailable or changed")
	}
	// Only the card service can grant write access to the public image.
	if err := g.share(g.card, true); err != nil {
		return err
	}
	g.lun, g.disk = lun, g.card.path
	if !g.canShare() {
		return errors.Join(errors.New("SD changed before USB setup"), g.releasePC())
	}
	if err := g.write(lun+"file", g.disk); err != nil {
		return err
	}
	if field(g.root+lun+"file") != g.disk || field(g.root+lun+"ro") != "0" {
		return errors.New("PC disk did not bind for transfers")
	}
	return nil
}

func (g *gadget) configure(mode string) error {
	if mode == "pc" && !g.canShare() {
		return errors.New("SD card unavailable or changed")
	}
	if mode == "charge" && g.lun == "" {
		// A controller with no Android function can go straight to HID.
		if _, err := os.Stat(g.root + "enable"); os.IsNotExist(err) || field(g.root+"enable") == "0" {
			return nil
		}
	}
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
	if mode == "pc" && !g.canShare() {
		return errors.Join(errors.New("SD card removed during USB setup"), g.releasePC())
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
