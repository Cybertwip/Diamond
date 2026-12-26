// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package main

import (
	"context"
	"crypto/rand"
	"encoding/binary"
	"errors"
	"fmt"
	"os"
	"path/filepath"
	"strconv"
	"strings"
	"time"
)

type j36USBLink struct {
	path   string // host controller and hub ports, stable across USB address changes
	loader bool   // USB 2.0, bcdDevice 2.01
	mbps   int
}

func j36LinkOf(port mtkPort) j36USBLink {
	if p, ok := port.(interface{ j36Link() j36USBLink }); ok {
		return p.j36Link()
	}
	return j36USBLink{}
}

func j36TTYLink(device string) j36USBLink {
	return j36TTYLinkAt("/sys/class/tty", device)
}

func j36TTYLinkAt(sysRoot, device string) j36USBLink {
	dir, err := filepath.EvalSymlinks(filepath.Join(sysRoot, filepath.Base(device), "device"))
	if err != nil {
		return j36USBLink{}
	}
	for ; filepath.Dir(dir) != dir; dir = filepath.Dir(dir) {
		read := func(name string) string {
			b, _ := os.ReadFile(filepath.Join(dir, name))
			return strings.TrimSpace(string(b))
		}
		if read("idVendor") == "0e8d" && read("idProduct") == "0003" {
			speed, _ := strconv.Atoi(read("speed"))
			return j36USBLink{path: dir, loader: read("bcdDevice") == "0201", mbps: speed}
		}
	}
	return j36USBLink{}
}

type j36USBReopen func(context.Context, string) (mtkPort, string, error)

func (c *mtkSerialClient) waitJ36SwitchAck(seq uint32) error {
	deadline := time.Now().Add(2 * time.Second)
	for time.Now().Before(deadline) {
		f, err := c.readMTKFeedFrame(time.Until(deadline))
		if err != nil {
			return fmt.Errorf("J36 USB handover ACK: %w", err)
		}
		if f.Type == mtkFeedFrameHello || f.Type == mtkFeedFrameLog {
			continue // a queued response to a readiness probe
		}
		if f.Type != mtkFeedFrameAck || f.Seq != seq || len(f.Payload) < 4 || binary.LittleEndian.Uint32(f.Payload) != 0 {
			return errors.New("J36 USB handover rejected or invalid ACK")
		}
		return nil
	}
	return errors.New("timed out waiting for J36 USB handover ACK")
}

// A single bounded handover, before partition checks or START. Never follow
// another port, start another loader, or signal a retry of the board command.
func reopenJ36USB(ctx context.Context, path string) (mtkPort, string, error) {
	wait, cancel := context.WithTimeout(ctx, 15*time.Second)
	defer cancel()
	for {
		if err := boardPoll(wait); err != nil {
			return nil, "", err
		}
		devices, err := listBoardMTKDevicesAt(path)
		if err != nil {
			return nil, "", err
		}
		device, count := boardBROM(devices, "auto")
		if count == 0 {
			continue
		}
		if count != 1 {
			return nil, "", errors.New("ambiguous J36 USB loader")
		}
		// Use the operation context for IO after this function returns.
		port, err := openBoardMTKPort(ctx, device)
		if errors.Is(err, errBoardConnectAgain) {
			// Linux may publish the sysfs entry before the tty is ready.
			continue
		}
		if err != nil {
			return nil, "", err
		}
		return port, device.ID, nil
	}
}

func (c *mtkSerialClient) prepareJ36USB(ctx context.Context, hello mtkFeedHello, reopen j36USBReopen) (mtkFeedHello, error) {
	link := j36LinkOf(c.port)
	active := hello.Flags&mtkFeedUSBActive != 0
	if active != link.loader || (active && hello.Flags&mtkFeedCapUSBSwitch == 0) ||
		(!active && hello.Flags&mtkFeedUSBHighSpeed != 0) {
		return hello, errors.New("J36 USB descriptor and loader capabilities disagree")
	}
	if hello.Flags&mtkFeedCapUSBSwitch == 0 {
		fmt.Println("Using the ROM USB link. For high speed, use a current loader and enter download mode from power off.")
		return hello, nil
	}
	if hello.Name != "MVIIFlash MT6592 USER PIO" || hello.BlockSize != 512 || hello.MaxChunk != mtkFeedDefaultChunkSize {
		return hello, errors.New("unexpected J36 USB loader identity")
	}
	if !active {
		if link.path == "" || envFlag("MVII_MTK_FEED_ROM_USB") {
			fmt.Println("Using the ROM USB link (high-speed handover disabled or USB port path unavailable).")
			return hello, nil
		}
		if err := ctx.Err(); err != nil {
			return hello, err
		}
		var token [16]byte
		if _, err := rand.Read(token[:]); err != nil {
			return hello, err
		}
		seq := binary.LittleEndian.Uint32(token[:]) | 0x80000000
		fmt.Println("Switching the J36 loader to USB 2.0 bulk transfers...")
		if err := c.writeMTKFeedFrame(mtkFeedFrameUSBSwitch, seq, token[:]); err != nil {
			return hello, fmt.Errorf("request J36 USB handover: %w", err)
		}
		if err := c.waitJ36SwitchAck(seq); err != nil {
			return hello, err
		}
		_ = c.port.Close()
		port, id, err := reopen(ctx, link.path)
		if err != nil {
			return hello, fmt.Errorf("J36 USB handover failed before writing: %v. Power off and reconnect, or set MVII_MTK_FEED_ROM_USB=1 for ROM USB", err)
		}
		c.port, c.device = port, id
		next := j36LinkOf(port)
		if !next.loader || next.path != link.path {
			return hello, errors.New("J36 USB port changed during handover")
		}
		reply, ready, err := c.probeMTKFeedPayloadQuick()
		if !ready || err != nil {
			return hello, fmt.Errorf("J36 USB handover HELLO failed: %v", err)
		}
		if reply.USBToken != token || reply.Name != hello.Name || reply.MaxChunk != hello.MaxChunk ||
			reply.BlockSize != hello.BlockSize || reply.Flags&^mtkFeedUSBHighSpeed != hello.Flags|mtkFeedUSBActive {
			return hello, errors.New("J36 USB session changed during handover")
		}
		link, hello = next, reply
	}
	if !link.loader || hello.USBToken == [16]byte{} ||
		(link.mbps != 0 && (link.mbps == 480) != (hello.Flags&mtkFeedUSBHighSpeed != 0)) {
		return hello, errors.New("inconsistent J36 USB link or loader identity")
	}
	if hello.Flags&mtkFeedUSBHighSpeed != 0 {
		fmt.Println("J36 USB high-speed (480 Mbit/s, 512-byte bulk packets).")
	} else {
		fmt.Println("J36 USB full-speed (12 Mbit/s). Check the cable, hub and OTG port for high-speed support.")
	}
	return hello, nil
}
