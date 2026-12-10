package main

import (
	"bytes"
	"encoding/binary"
	"errors"
	"os"
	"path/filepath"
	"testing"
	"time"
)

type noResetRecordingPort struct {
	writes [][]byte
	closed bool
}

func (p *noResetRecordingPort) WriteAll(data []byte, _ time.Duration) error {
	p.writes = append(p.writes, append([]byte(nil), data...))
	return nil
}
func (p *noResetRecordingPort) ReadExact(int, time.Duration) ([]byte, error) {
	return nil, errors.New("unexpected read")
}
func (p *noResetRecordingPort) DiscardInput(time.Duration) error { return nil }
func (p *noResetRecordingPort) Close() error                     { p.closed = true; return nil }

func TestMTKFeedNoResetBlocksResetRequestsAndStartFlags(t *testing.T) {
	port := &noResetRecordingPort{}
	client := &mtkSerialClient{port: port, feedNoReset: true}
	checks := []func() error{
		func() error { return client.resetPreloaderToBROM() },
		func() error { _, err := client.requestMTKFeedPayloadResetQuick(); return err },
		func() error { return client.requestMTKFeedPayloadReboot(1) },
		func() error { return client.requestMTKFeedPayloadRebootWithReason(2, "test") },
		func() error { return client.writeMTKFeedFrame(mtkFeedFrameReboot, 3, nil) },
		func() error { return client.writeMTKFeedFrameTimeout(mtkFeedFrameReboot, 4, nil, time.Second) },
		func() error { return client.writeMTKFeedFrame(mtkFeedFrameRebootNormal, 6, nil) },
		func() error { return client.writeMTKFeedFrameTimeout(mtkFeedFrameRebootNormal, 7, nil, time.Second) },
	}
	for _, flag := range []uint32{mtkFeedFlagRebootAfterFlash, mtkFeedFlagBootAfterFlash} {
		start := buildMTKFeedStartPayload(j36UltraScatterBootImageOffset, 512, 512, 8, 512, 512, flag, [32]byte{})
		checks = append(checks, func() error { return client.writeMTKFeedFrame(mtkFeedFrameStart, 5, start) })
	}
	for i, check := range checks {
		if err := check(); err == nil {
			t.Fatalf("reset path %d unexpectedly succeeded", i)
		}
	}
	if len(port.writes) != 0 {
		t.Fatalf("reset policy allowed %d transport writes", len(port.writes))
	}
}

func TestMTKFeedNoResetInterruptOnlyClosesPort(t *testing.T) {
	port := &noResetRecordingPort{}
	closeMTKFeedOnInterrupt(&mtkSerialClient{port: port, feedNoReset: true})
	if !port.closed || len(port.writes) != 0 {
		t.Fatalf("interrupt: closed=%t writes=%d", port.closed, len(port.writes))
	}
}

func TestMTKFeedLegacyInterruptStillRequestsReset(t *testing.T) {
	port := &noResetRecordingPort{}
	closeMTKFeedOnInterrupt(&mtkSerialClient{port: port})
	if !port.closed || len(port.writes) != 1 {
		t.Fatalf("legacy interrupt: closed=%t writes=%d", port.closed, len(port.writes))
	}
	frame, err := decodeMTKFeedFrame(port.writes[0])
	if err != nil || frame.Type != mtkFeedFrameReboot {
		t.Fatalf("legacy interrupt frame: %+v %v", frame, err)
	}
}

func TestMTKFeedNoResetRefusesPreloaderBeforeRegisterWrites(t *testing.T) {
	port := &recoveryProbeTestPort{t: t,
		writes:  [][]byte{{mtkCmdGetHWCode}, {mtkCmdGetBLVersion}},
		replies: [][]byte{{mtkCmdGetHWCode, 0x65, 0x92, 0, 0}, {1}},
	}
	client := &mtkSerialClient{port: port, feedNoReset: true, commandTimeout: time.Second, writeTimeout: time.Second}
	if err := client.probeMT6592Once(); !errors.Is(err, errMTKBROMRecovery) {
		t.Fatalf("expected manual BROM entry error, got %v", err)
	}
	if len(port.writes) != 0 || port.response.Len() != 0 || client.isBROM {
		t.Fatal("read-only loader identification did not complete")
	}
}

func TestMTKFeedNoResetOverridesDefaultAndRecoveryChoices(t *testing.T) {
	for _, reuse := range []bool{false, true} {
		for _, recover := range []bool{false, true} {
			options := normalizeMTKSerialConnectOptions(mtkSerialConnectOptions{reuseFeedPayload: reuse, recoverFeedPayload: recover, noReset: true})
			if !options.reuseFeedPayload || options.recoverFeedPayload || !options.noReset {
				t.Fatalf("unsafe options: %+v", options)
			}
		}
	}
	cfg := config{mtkFeedNoReset: true, mtkFeedReboot: true}
	if msg := applyDefaultMTKFeedReboot(&cfg, "boot.img"); msg != "" || cfg.mtkFeedReboot || !cfg.mtkFeedRebootSet {
		t.Fatalf("no-reset policy lost to default: %+v %q", cfg, msg)
	}
	cfg.mtkFeedReboot, cfg.mtkFeedBootPreloader, cfg.mtkFeedFollowBoot = true, true, true
	if path, err := bootPreloaderAfterMTKFeed(cfg); err != nil || path != "" {
		t.Fatalf("post-flash boot was not suppressed: %q %v", path, err)
	}
	if err := followMTKFeedBoot(cfg); err != nil {
		t.Fatal(err)
	}
}

type noResetHelloPort struct {
	t        *testing.T
	response bytes.Buffer
	requests int
}

func (p *noResetHelloPort) WriteAll(data []byte, _ time.Duration) error {
	frame, err := decodeMTKFeedFrame(data)
	if err != nil || frame.Type != mtkFeedFrameHello {
		p.t.Fatalf("resident detection sent a non-HELLO frame: %+v %v", frame, err)
	}
	p.requests++
	hello := make([]byte, 12)
	binary.LittleEndian.PutUint32(hello[0:4], 65536)
	binary.LittleEndian.PutUint32(hello[4:8], 512)
	hello = append(hello, []byte("MVIIFlash MT6592 USER PIO\x00")...)
	p.response.Write(encodeMTKFeedFrame(mtkFeedFrameHello, frame.Seq, hello))
	return nil
}
func (p *noResetHelloPort) ReadExact(n int, _ time.Duration) ([]byte, error) {
	if p.response.Len() < n {
		p.t.Fatalf("unexpected HELLO read of %d bytes", n)
	}
	return p.response.Next(n), nil
}
func (p *noResetHelloPort) DiscardInput(time.Duration) error { return nil }
func (p *noResetHelloPort) Close() error                     { return nil }

func TestMTKFeedNoResetAllowsReadOnlyResidentHello(t *testing.T) {
	port := &noResetHelloPort{t: t}
	client := &mtkSerialClient{port: port, feedNoReset: true}
	hello, ready, err := client.probeMTKFeedPayloadQuick()
	if err != nil || !ready || hello.BlockSize != 512 || port.requests != 1 {
		t.Fatalf("resident HELLO: %+v ready=%t requests=%d err=%v", hello, ready, port.requests, err)
	}
}

func TestMTKFeedNoResetSegmentedSuccessAndRecoveryNeverReset(t *testing.T) {
	const length, limit, chunk = 2048, 1024, 512
	image := bytes.Repeat([]byte{0x5a}, length)
	path := filepath.Join(t.TempDir(), "boot.img")
	if err := os.WriteFile(path, image, 0600); err != nil {
		t.Fatal(err)
	}
	for _, failures := range []int{0, 2} {
		t.Run(string(rune('0'+failures))+" failures", func(t *testing.T) {
			attempts := 0
			var completed []feedSession
			var starts []uint64
			var failed bool
			var port *segmentedFeedTestPort
			connect := func(cfg config, _ mtkFeedPayloadImage) (*mtkSerialClient, mtkFeedHello, func(), error) {
				attempts++
				if !cfg.mtkFeedNoReset || !cfg.mtkFeedReuse {
					t.Fatalf("retry discarded no-reset policy: %+v", cfg)
				}
				if attempts <= failures {
					return nil, mtkFeedHello{}, func() {}, errors.New("simulated connection failure")
				}
				port = &segmentedFeedTestPort{t: t, image: image, base: j36UltraScatterBootImageOffset, limit: limit, completed: &completed, starts: &starts, failed: &failed}
				return &mtkSerialClient{port: port, feedNoReset: true}, mtkFeedHello{BlockSize: 512, MaxChunk: chunk}, func() {}, nil
			}
			cfg := config{mtkFeedNoReset: true, mtkFeedReboot: true}
			if err := feedPayloadMTKSerialSegmented(cfg, mtkFeedPayloadImage{}, path, length, j36UltraScatterBootImageOffset, length, 8, chunk, mtkFeedFlagRebootAfterFlash, limit, connect); err != nil {
				t.Fatal(err)
			}
			if attempts != failures+1 || len(completed) != 2 || port == nil || !port.closed {
				t.Fatalf("attempts=%d completed=%d port=%+v", attempts, len(completed), port)
			}
		})
	}
}
