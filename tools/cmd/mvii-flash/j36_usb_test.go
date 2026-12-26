// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package main

import (
	"bytes"
	"context"
	"encoding/binary"
	"errors"
	"math/rand"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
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
	for _, mode := range []string{"high speed", "full speed", "wrong port", "wrong token", "missing token", "wrong speed", "wrong loader", "rejected", "empty ack", "stale ack", "disappeared", "canceled"} {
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
				if mode == "empty ack" {
					return encodeMTKFeedFrame(mtkFeedFrameAck, f.Seq, nil)
				}
				if mode == "stale ack" {
					f.Seq++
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
				if mode == "empty ack" || mode == "stale ack" || mode == "rejected" {
					t.Fatal("detached without a valid ACK")
				}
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

func TestJ36USBShortCommands(t *testing.T) {
	for _, action := range []string{"apps", "diamond"} {
		for _, flags := range [][]string{nil, {"--verify", "--reboot", "--dry-run"}, {"--image", "test.img", "--no-pre-read"}} {
			args := append([]string{action}, flags...)
			got, err := parseBoardOptions(args)
			if err != nil {
				t.Fatal(err)
			}
			want, err := parseBoardOptions(append([]string{"j36-ultra"}, args...))
			if err != nil || got != want || got.yes || got.board != "j36-ultra" || got.action != action {
				t.Fatalf("%q got %+v, want %+v: %v", args, got, want, err)
			}
		}
	}
}

// Pass the host's actual wire bytes to the loader's C frame reader. Only
// USB input and the eMMC sink are replaced with stdin and stdout.
func TestJ36USBWireData(t *testing.T) {
	cc, err := exec.LookPath("cc")
	if err != nil {
		t.Skip("native C compiler unavailable")
	}
	const dir = "../../../MVII/flash"
	data, err := os.ReadFile(filepath.Join(dir, "flash_stage.c"))
	if err != nil {
		t.Fatal(err)
	}
	source := string(data)
	program := boardPayloadFixtureHeader + source[strings.Index(source, "enum {"):strings.Index(source, "typedef int (*usb_data_fn)")] + j36WireStubs
	for _, sig := range []string{"struct frame {", "static void copy_bytes(", "static uint16_t get_le16(",
		"static uint32_t get_le32(", "static void crc32_init(", "static uint32_t crc32_ieee(",
		"static uint8_t* frame_buffer(", "static int read_frame("} {
		program += boardPayloadFunction(t, source, sig) + ";\n"
	}
	program += j36WireSink + boardPayloadFunction(t, source, "static void handle_compressed_data(") + j36WireMain
	tmp := t.TempDir()
	path, bin := filepath.Join(tmp, "wire.c"), filepath.Join(tmp, "wire")
	if err := os.WriteFile(path, []byte(program), 0600); err != nil {
		t.Fatal(err)
	}
	if output, err := exec.Command(cc, "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror", "-I"+dir, path, "-o", bin).CombinedOutput(); err != nil {
		t.Fatalf("compile wire fixture: %v\n%s", err, output)
	}

	const chunk, start, target = 65536, 512, 0x100000
	input := make([]byte, start+3*chunk+143)
	rand.New(rand.NewSource(7)).Read(input[start : start+chunk])
	copy(input[start+2*chunk:], bytes.Repeat([]byte("MT6592 bulk data"), chunk/16))
	copy(input[start+3*chunk:], "tail")
	port := &j36TestPort{}
	port.reply = func(f mtkFeedFrame) []byte {
		return encodeMTKFeedFrame(mtkFeedFrameAck, f.Seq, make([]byte, 5))
	}
	c := &mtkSerialClient{port: port, feedNoReset: true, feedPayloadHello: mtkFeedHello{Flags: mtkFeedCapLZ4 | mtkFeedUSBActive | mtkFeedUSBHighSpeed}}
	seq, err := c.streamMTKFeedFileRange(bytes.NewReader(input), uint64(len(input)), target, start, 3*chunk+512, chunk, 7)
	if err != nil || seq != 11 || len(port.writes) != 4 {
		t.Fatalf("stream returned seq %d, writes %d, err %v", seq, len(port.writes), err)
	}
	// Exercise both kinds of corruption. The second passes the wire CRC
	// but has the wrong expected CRC for the decompressed bytes.
	badWire := bytes.Clone(port.writes[0])
	badWire[len(badWire)-1] ^= 1
	badData := bytes.Clone(port.writes[1])
	badData[mtkFeedHeaderSize+20] ^= 1
	putMTKFeedHeader(badData, mtkFeedFrameDataLZ4, 11)
	cmd := exec.Command(bin)
	cmd.Stdin = bytes.NewReader(bytes.Join(append(port.writes, badWire, badData), nil))
	var stderr bytes.Buffer
	cmd.Stderr = &stderr
	got, err := cmd.Output()
	if err != nil {
		t.Fatalf("wire fixture: %v\n%s", err, stderr.String())
	}
	want := make([]byte, 3*chunk+512)
	copy(want, input[start:])
	if !bytes.Equal(got, want) {
		t.Fatalf("loader decoded incorrect data (%d bytes)", len(got))
	}
}

const j36WireStubs = `
#include <stdio.h>
#include "feed_lz4.h"
#include "feed_usb.c"
void feed_usb_enable_cache(void) { assert(0); }
static uint32_t crc_table[4][256], g_started=FEED_WRITING, written, errors;
static _Alignas(4) uint8_t g_frame_payload[MAX_FRAME_PAYLOAD+(MAX_FEED_CHUNK>>8)+32];
static int usb_read_exact(void *dst, uint32_t n) { return fread(dst,1,n,stdin)==n; }
static void send_status(uint16_t kind, uint32_t seq, uint32_t code, const char *msg) {
    assert(kind==FRAME_ERROR && seq==11 && code==FLASH_ERR_FRAME && msg); errors++;
}
`

const j36WireSink = `
static void handle_data(const struct frame *f) {
    uint64_t target, stream;
    memcpy(&target,g_frame_payload,8);
    memcpy(&stream,g_frame_payload+8,8);
    assert(stream==written && target==0x100000u+written);
    written+=f->len-16;
    assert(fwrite(g_frame_payload+16,1,f->len-16,stdout)==f->len-16);
}
`

const j36WireMain = `
int main(void) {
    crc32_init();
    for (unsigned i=0;i<4;i++) {
        uint8_t buf[16];
        memcpy(buf+i,"123456789",9);
        assert(crc32_ieee(buf+i,9)==0xcbf43926u);
    }
    for (packet=64;packet<=512;packet*=8) {
        for (unsigned type=2;type<=7;type+=5) {
            assert(descriptor(type<<8)==67 && control[1]==type);
            unsigned size=type==2 ? packet : 576-packet;
            assert(get_le16(control+57)==size && get_le16(control+64)==size);
        }
    }
    struct frame f;
    for (unsigned seq=7;seq<=10;seq++) {
        assert(read_frame(&f)==0 && f.seq==seq);
        if (seq==7) { assert(f.type==FRAME_DATA); handle_data(&f); }
        else { assert(f.type==FRAME_DATA_LZ4); handle_compressed_data(&f); }
    }
    assert(!errors && read_frame(&f)==-3);
    assert(read_frame(&f)==0 && f.type==FRAME_DATA_LZ4);
    handle_compressed_data(&f);
    assert(errors==1 && getchar()==EOF);
    return 0;
}
`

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

func TestJ36USBRejectInconsistentCapabilities(t *testing.T) {
	for _, tc := range []struct {
		loader bool
		flags  uint32
	}{
		{true, 0},
		{true, mtkFeedUSBActive},
		{false, mtkFeedUSBHighSpeed | mtkFeedCapUSBSwitch},
		{false, mtkFeedUSBActive | mtkFeedCapUSBSwitch},
	} {
		p := &j36TestPort{link: j36USBLink{path: "20-1.1", loader: tc.loader}}
		c := &mtkSerialClient{port: p, feedNoReset: true}
		h := mtkFeedHello{MaxChunk: 65536, BlockSize: 512, Name: "MVIIFlash MT6592 USER PIO", Flags: tc.flags}
		if _, err := c.prepareJ36USB(context.Background(), h, nil); err == nil || len(p.writes) != 0 {
			t.Fatalf("accepted inconsistent USB device %+v", tc)
		}
	}
}
