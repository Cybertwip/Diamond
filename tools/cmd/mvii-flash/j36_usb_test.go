// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package main

import (
	"bytes"
	"context"
	"encoding/binary"
	"errors"
	"testing"
	"time"
)

type j36TestPort struct {
	noResetRecordingPort
	link     j36USBLink
	response bytes.Buffer
	reply    func(mtkFeedFrame) []byte
}

func (p *j36TestPort) j36Link() j36USBLink { return p.link }

func (p *j36TestPort) ReadExact(n int, _ time.Duration) ([]byte, error) {
	if p.response.Len() < n {
		return nil, context.DeadlineExceeded
	}
	return p.response.Next(n), nil
}

func (p *j36TestPort) WriteAll(b []byte, timeout time.Duration) error {
	if p.closed {
		return errors.New("closed USB port")
	}
	f, err := decodeMTKFeedFrame(b)
	if err != nil {
		return err
	}
	p.response.Write(p.reply(f))
	return p.noResetRecordingPort.WriteAll(b, timeout)
}

func TestJ36USBHandover(t *testing.T) {
	const flags = mtkFeedCapLZ4 | mtkFeedCapRebootNormal | mtkFeedCapUSBSwitch
	initial := mtkFeedHello{MaxChunk: 65536, BlockSize: 512, Flags: flags, Name: "MVIIFlash MT6592 USER PIO"}
	for _, mode := range []string{"high speed", "full speed", "wrong port", "wrong token", "missing token", "wrong speed", "wrong loader", "rejected", "disappeared", "canceled"} {
		t.Run(mode, func(t *testing.T) {
			t.Setenv("MVII_MTK_FEED_ROM_USB", "")
			first := &j36TestPort{link: j36USBLink{path: "20-1.1", mbps: 12}}
			second := &j36TestPort{link: j36USBLink{path: first.link.path, loader: true, mbps: 480}}
			var token []byte
			first.reply = func(f mtkFeedFrame) []byte {
				if f.Type != mtkFeedFrameUSBSwitch || len(f.Payload) != 16 || token != nil {
					t.Fatalf("unexpected switch %+v", f)
				}
				token = bytes.Clone(f.Payload)
				if mode == "rejected" {
					return encodeMTKFeedFrame(mtkFeedFrameError, f.Seq, []byte{3, 16, 0, 0})
				}
				return encodeMTKFeedFrame(mtkFeedFrameAck, f.Seq, make([]byte, 5))
			}
			if mode == "wrong port" {
				second.link.path = "20-1.2"
			}
			if mode == "full speed" || mode == "wrong speed" {
				second.link.mbps = 12
			}
			second.reply = func(f mtkFeedFrame) []byte {
				if f.Type != mtkFeedFrameHello {
					t.Fatalf("unexpected command %+v", f)
				}
				b := make([]byte, 12)
				binary.LittleEndian.PutUint32(b, 65536)
				binary.LittleEndian.PutUint32(b[4:], 512)
				caps := uint32(flags | mtkFeedUSBActive)
				if mode != "full speed" {
					caps |= mtkFeedUSBHighSpeed
				}
				binary.LittleEndian.PutUint32(b[8:], caps)
				b = append(b, initial.Name...)
				if mode == "wrong loader" {
					b[12] = '?'
				}
				b = append(b, 0)
				if mode == "wrong token" {
					token[0] ^= 1
				}
				if mode != "missing token" {
					b = append(b, token...)
				}
				return encodeMTKFeedFrame(mtkFeedFrameHello, f.Seq, b)
			}
			client := &mtkSerialClient{port: first, feedNoReset: true}
			reopen := func(ctx context.Context, path string) (mtkPort, string, error) {
				if !first.closed || path != first.link.path || token == nil {
					t.Fatal("handover did not pin the old port")
				}
				if mode == "disappeared" {
					return nil, "", errBoardConnectAgain
				}
				return second, "usb:020:062", nil
			}
			ctx, cancel := context.WithCancel(context.Background())
			defer cancel()
			if mode == "canceled" {
				cancel()
			}
			h, err := client.prepareJ36USB(ctx, initial, reopen)
			if mode == "high speed" || mode == "full speed" {
				if err != nil || client.port != second || client.device != "usb:020:062" || h.Flags&mtkFeedUSBActive == 0 || len(second.writes) != 1 || !client.feedNoReset {
					t.Fatal(h, err)
				}
				// A second board command reuses the live link without detaching it.
				if _, err := client.prepareJ36USB(ctx, h, nil); err != nil || len(second.writes) != 1 {
					t.Fatal(err)
				}
			} else if err == nil || errors.Is(err, errBoardConnectAgain) {
				t.Fatalf("unsafe handover result %v", err)
			}
			if mode == "canceled" && len(first.writes) > 0 {
				t.Fatal("cancellation ignored")
			}
			if mode == "wrong port" && len(second.writes) > 0 {
				t.Fatal("probed a replacement port")
			}
		})
	}
}

func TestJ36USBLegacyFallback(t *testing.T) {
	for _, mode := range []string{"legacy", "missing topology", "opt out"} {
		t.Run(mode, func(t *testing.T) {
			h := mtkFeedHello{MaxChunk: 65536, BlockSize: 512, Name: "MVIIFlash MT6592 USER PIO", Flags: mtkFeedCapLZ4 | mtkFeedCapUSBSwitch}
			p := &j36TestPort{link: j36USBLink{path: "20-1.1", mbps: 12}}
			t.Setenv("MVII_MTK_FEED_ROM_USB", "")
			switch mode {
			case "legacy":
				h.Flags = mtkFeedCapLZ4
			case "missing topology":
				p.link.path = ""
			case "opt out":
				t.Setenv("MVII_MTK_FEED_ROM_USB", "1")
			}
			c := &mtkSerialClient{port: p, feedNoReset: true}
			if got, err := c.prepareJ36USB(context.Background(), h, nil); err != nil || got != h || p.closed || len(p.writes) != 0 {
				t.Fatal(got, err)
			}
		})
	}
}
