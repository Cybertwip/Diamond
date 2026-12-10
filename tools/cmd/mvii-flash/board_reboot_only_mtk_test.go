package main

import (
	"bytes"
	"context"
	"encoding/binary"
	"errors"
	"io"
	"strings"
	"testing"
	"time"
)

type boardRebootROMCommand struct {
	write, reply []byte
	err          error
}
type boardRebootROMPort struct {
	t          *testing.T
	commands   []boardRebootROMCommand
	pending    bytes.Buffer
	writes     [][]byte
	afterWrite func([]byte)
}

func (p *boardRebootROMPort) WriteAll(data []byte, _ time.Duration) error {
	p.t.Helper()
	if len(p.commands) == 0 || !bytes.Equal(data, p.commands[0].write) {
		p.t.Fatalf("unexpected reboot protocol write %x", data)
	}
	command := p.commands[0]
	p.commands = p.commands[1:]
	p.writes = append(p.writes, append([]byte(nil), data...))
	p.pending.Write(command.reply)
	if p.afterWrite != nil {
		p.afterWrite(data)
	}
	return command.err
}
func (p *boardRebootROMPort) ReadExact(n int, _ time.Duration) ([]byte, error) {
	if p.pending.Len() < n {
		return nil, context.DeadlineExceeded
	}
	return p.pending.Next(n), nil
}
func (p *boardRebootROMPort) DiscardInput(time.Duration) error { return nil }
func (p *boardRebootROMPort) Close() error                     { return nil }
func (p *boardRebootROMPort) add(write, reply []byte) {
	p.commands = append(p.commands, boardRebootROMCommand{write: write, reply: reply})
}
func (p *boardRebootROMPort) handshake() {
	for i, a := range []byte{0xa0, 0x0a, 0x50, 0x05} {
		p.add([]byte{a}, []byte{[]byte{0x5f, 0xf5, 0xaf, 0xfa}[i]})
	}
}
func (p *boardRebootROMPort) hardware(code uint16) {
	p.add([]byte{mtkCmdGetHWCode}, []byte{mtkCmdGetHWCode, byte(code >> 8), byte(code), 0, 0})
}
func (p *boardRebootROMPort) permission(raw uint32, status uint16) {
	reply := append([]byte{mtkCmdGetTargetConfig}, uint32Bytes(raw)...)
	reply = append(reply, byte(status>>8), byte(status))
	p.add([]byte{mtkCmdGetTargetConfig}, reply)
}
func (p *boardRebootROMPort) mode(version byte) { p.add([]byte{mtkCmdGetBLVersion}, []byte{version}) }
func (p *boardRebootROMPort) readReg(address, value uint32) {
	p.add([]byte{mtkCmdRead32}, []byte{mtkCmdRead32})
	p.add(uint32Bytes(address), uint32Bytes(address))
	reply := append(uint32Bytes(1), 0, 0)
	reply = append(reply, uint32Bytes(value)...)
	reply = append(reply, 0, 0)
	p.add(uint32Bytes(1), reply)
}
func (p *boardRebootROMPort) writeReg(address, value uint32) {
	p.add([]byte{mtkCmdWrite32}, []byte{mtkCmdWrite32})
	p.add(uint32Bytes(address), uint32Bytes(address))
	p.add(uint32Bytes(1), append(uint32Bytes(1), 0, 0))
	p.add(uint32Bytes(value), append(uint32Bytes(value), 0, 0))
}
func (p *boardRebootROMPort) latch(clear bool) {
	p.readReg(mtkMT6592ResetControl, 3)
	p.writeReg(mtkMT6592MiscLock, mtkMiscLockKeyMagic)
	p.writeReg(mtkMT6592ResetControl, 2)
	p.writeReg(mtkMT6592MiscLock, 0)
	p.writeReg(mtkMT6592USBDLFlag, 0)
	value := uint32(0)
	if !clear {
		value = 1
	}
	p.readReg(mtkMT6592USBDLFlag, value)
	p.readReg(mtkMT6592ResetControl, 2)
}
func (p *boardRebootROMPort) normalReset() {
	p.writeReg(mtkMT6592WatchdogBase+8, mtkWatchdogRestart)
	p.writeReg(mtkMT6592WatchdogBase, mtkWatchdogRebootMode)
	p.writeReg(mtkMT6592WatchdogBase+0x14, mtkWatchdogSoftwareRst)
}
func (p *boardRebootROMPort) client() *mtkSerialClient {
	return &mtkSerialClient{port: p, feedNoReset: true, feedQuiet: true, commandTimeout: time.Second, writeTimeout: time.Second}
}
func (p *boardRebootROMPort) complete() {
	p.t.Helper()
	if len(p.commands) != 0 || p.pending.Len() != 0 {
		p.t.Fatalf("incomplete protocol: commands=%d bytes=%d", len(p.commands), p.pending.Len())
	}
}

func TestBoardMTKRebootOnlyFreshDownloadNoLoaderOrStorageCommands(t *testing.T) {
	for _, version := range []byte{mtkCmdGetBLVersion, 1} {
		p := &boardRebootROMPort{t: t}
		p.handshake()
		p.hardware(mtkHWCodeMT6592)
		p.permission(0, 0)
		p.mode(version)
		p.latch(true)
		p.normalReset()
		client := p.client()
		if err := rebootBoardMTKTransport(context.Background(), client, io.Discard, time.Second); err != nil {
			t.Fatal(err)
		}
		p.complete()
		if !client.feedNoReset || client.isBROM != (version == mtkCmdGetBLVersion) {
			t.Fatal("mode/automatic-reset policy changed")
		}
	}
}

func TestBoardMTKRebootOnlyIdentityAndProtectionBeforeAnyRegisterWrite(t *testing.T) {
	for _, code := range []uint16{0, 0x6582, 0x6795} {
		p := &boardRebootROMPort{t: t}
		p.hardware(code)
		if err := rebootBoardMTKDownload(context.Background(), p.client(), io.Discard); err == nil || !strings.Contains(err.Error(), "exact MT6592") {
			t.Fatal(code, err)
		}
		p.complete()
	}
	for _, raw := range []uint32{1, 2, 4, 8, 16, 32, 64, 128, 256, 0xffffffff} {
		p := &boardRebootROMPort{t: t}
		p.hardware(mtkHWCodeMT6592)
		p.permission(raw, 0)
		if err := rebootBoardMTKDownload(context.Background(), p.client(), io.Discard); err == nil || !strings.Contains(err.Error(), "does not permit") {
			t.Fatal(raw, err)
		}
		p.complete()
	}
	p := &boardRebootROMPort{t: t}
	p.hardware(mtkHWCodeMT6592)
	p.permission(0, 0x1d0d)
	if err := rebootBoardMTKDownload(context.Background(), p.client(), io.Discard); err == nil || !strings.Contains(err.Error(), "permission state") {
		t.Fatal(err)
	}
	p.complete()
}

func TestBoardMTKRebootOnlyFailedLatchCannotTriggerWatchdog(t *testing.T) {
	p := &boardRebootROMPort{t: t}
	p.hardware(mtkHWCodeMT6592)
	p.permission(0, 0)
	p.mode(1)
	p.latch(false)
	if err := rebootBoardMTKDownload(context.Background(), p.client(), io.Discard); err == nil || !strings.Contains(err.Error(), "before watchdog") {
		t.Fatal(err)
	}
	p.complete()
}

func TestBoardMTKRebootOnlyDownloadCancellationBeforeVolatileWrites(t *testing.T) {
	ctx, cancel := context.WithCancel(context.Background())
	defer cancel()
	p := &boardRebootROMPort{t: t}
	p.hardware(mtkHWCodeMT6592)
	p.permission(0, 0)
	p.mode(1)
	p.afterWrite = func(data []byte) {
		if bytes.Equal(data, []byte{mtkCmdGetBLVersion}) {
			cancel()
		}
	}
	if err := rebootBoardMTKDownload(ctx, p.client(), io.Discard); !errors.Is(err, context.Canceled) {
		t.Fatal(err)
	}
	p.complete()
}

func TestBoardMTKRebootOnlyLostResetReplyIsUnconfirmedWithoutRetry(t *testing.T) {
	p := &boardRebootROMPort{t: t}
	p.hardware(mtkHWCodeMT6592)
	p.permission(0, 0)
	p.mode(1)
	p.latch(true)
	p.normalReset()
	last := len(p.commands) - 1
	p.commands[last].reply = uint32Bytes(mtkWatchdogSoftwareRst) // Last status is lost after the reset write.
	err := rebootBoardMTKDownload(context.Background(), p.client(), io.Discard)
	var unconfirmed *boardRebootOnlyUnconfirmedError
	if !errors.As(err, &unconfirmed) || !errors.Is(err, context.DeadlineExceeded) {
		t.Fatal(err)
	}
	p.complete()
}

func TestBoardMTKRebootOnlyCancellationAfterWatchdogWriteIsUnconfirmed(t *testing.T) {
	ctx, cancel := context.WithCancel(context.Background())
	defer cancel()
	p := &boardRebootROMPort{t: t}
	p.hardware(mtkHWCodeMT6592)
	p.permission(0, 0)
	p.mode(1)
	p.latch(true)
	p.writeReg(mtkMT6592WatchdogBase+8, mtkWatchdogRestart)
	p.afterWrite = func(data []byte) {
		if bytes.Equal(data, uint32Bytes(mtkWatchdogRestart)) {
			cancel()
		}
	}
	err := rebootBoardMTKDownload(ctx, p.client(), io.Discard)
	var unconfirmed *boardRebootOnlyUnconfirmedError
	if !errors.As(err, &unconfirmed) || !errors.Is(err, context.Canceled) {
		t.Fatal(err)
	}
	p.complete()
}

type boardRebootResidentPort struct {
	t          *testing.T
	hello      mtkFeedHello
	writes     []mtkFeedFrame
	pending    bytes.Buffer
	resetReply func(uint32) []byte
	writeError error
	afterHello func()
}

func (p *boardRebootResidentPort) WriteAll(data []byte, _ time.Duration) error {
	p.t.Helper()
	frame, err := decodeMTKFeedFrame(data)
	if err != nil {
		p.t.Fatal(err)
	}
	p.writes = append(p.writes, frame)
	switch frame.Type {
	case mtkFeedFrameHello:
		hello := make([]byte, 12)
		binary.LittleEndian.PutUint32(hello, p.hello.MaxChunk)
		binary.LittleEndian.PutUint32(hello[4:], p.hello.BlockSize)
		binary.LittleEndian.PutUint32(hello[8:], p.hello.Flags)
		hello = append(hello, []byte(p.hello.Name)...)
		p.pending.Write(encodeMTKFeedFrame(mtkFeedFrameHello, frame.Seq, hello))
		if p.afterHello != nil {
			p.afterHello()
		}
	case mtkFeedFrameRebootNormal:
		if len(frame.Payload) != 0 {
			p.t.Fatal("nonempty reboot command")
		}
		if p.writeError != nil {
			return p.writeError
		}
		if p.resetReply != nil {
			p.pending.Write(p.resetReply(frame.Seq))
		}
	default:
		p.t.Fatalf("unexpected storage, upload or BROM reset command 0x%x", frame.Type)
	}
	return nil
}
func (p *boardRebootResidentPort) ReadExact(n int, _ time.Duration) ([]byte, error) {
	if p.pending.Len() < n {
		return nil, context.DeadlineExceeded
	}
	return p.pending.Next(n), nil
}
func (p *boardRebootResidentPort) DiscardInput(time.Duration) error { return nil }
func (p *boardRebootResidentPort) Close() error                     { return nil }
func boardRebootResidentHello() mtkFeedHello {
	return mtkFeedHello{MaxChunk: 8192, BlockSize: 512, Flags: mtkFeedCapRebootNormal, Name: "MVIIFlash MT6592 USER PIO"}
}
func (p *boardRebootResidentPort) client() *mtkSerialClient {
	return &mtkSerialClient{port: p, feedNoReset: true, feedQuiet: true, commandTimeout: time.Second, writeTimeout: time.Second}
}
func boardRebootStatus(frameType uint16, sequence, status uint32) []byte {
	payload := make([]byte, 4)
	binary.LittleEndian.PutUint32(payload, status)
	return encodeMTKFeedFrame(frameType, sequence, payload)
}

func TestBoardMTKRebootOnlyResidentUsesOnlyHelloAndNormalReset(t *testing.T) {
	p := &boardRebootResidentPort{t: t, hello: boardRebootResidentHello(), resetReply: func(sequence uint32) []byte {
		stale := boardRebootStatus(mtkFeedFrameDone, sequence+1, 0)
		return append(stale, boardRebootStatus(mtkFeedFrameDone, sequence, 0)...)
	}}
	client := p.client()
	if err := rebootBoardMTKTransport(context.Background(), client, io.Discard, 0); err != nil {
		t.Fatal(err)
	}
	if len(p.writes) != 2 || p.writes[0].Type != mtkFeedFrameHello || p.writes[1].Type != mtkFeedFrameRebootNormal || !client.feedNoReset {
		t.Fatal(p.writes)
	}
}

func TestBoardMTKRebootOnlyRejectsOldOrUnknownResident(t *testing.T) {
	for _, name := range []string{"old", "wrong identity", "wrong block size"} {
		t.Run(name, func(t *testing.T) {
			hello := boardRebootResidentHello()
			switch name {
			case "old":
				hello.Flags = mtkFeedCapLZ4
			case "wrong identity":
				hello.Name = "Other MT6592 loader"
			case "wrong block size":
				hello.BlockSize = 4096
			}
			p := &boardRebootResidentPort{t: t, hello: hello}
			err := rebootBoardMTKResident(context.Background(), p.client(), hello, io.Discard)
			if err == nil || len(p.writes) != 0 {
				t.Fatal(p.writes, err)
			}
			if name == "old" && !strings.Contains(err.Error(), "no BROM reset") {
				t.Fatal(err)
			}
		})
	}
}

func TestBoardMTKRebootOnlyResidentCancellationAfterHello(t *testing.T) {
	ctx, cancel := context.WithCancel(context.Background())
	defer cancel()
	p := &boardRebootResidentPort{t: t, hello: boardRebootResidentHello(), afterHello: cancel}
	if err := rebootBoardMTKTransport(ctx, p.client(), io.Discard, 0); !errors.Is(err, context.Canceled) {
		t.Fatal(err)
	}
	if len(p.writes) != 1 || p.writes[0].Type != mtkFeedFrameHello {
		t.Fatal(p.writes)
	}
}

func TestBoardMTKRebootOnlyResidentRequiresMatchingDoneAndStatus(t *testing.T) {
	for _, name := range []string{"lost", "generic ACK", "wrong sequence", "truncated", "negative DONE", "ERROR", "write error"} {
		t.Run(name, func(t *testing.T) {
			p := &boardRebootResidentPort{t: t, hello: boardRebootResidentHello()}
			p.resetReply = func(sequence uint32) []byte {
				switch name {
				case "generic ACK":
					return boardRebootStatus(mtkFeedFrameAck, sequence, 0)
				case "wrong sequence":
					return boardRebootStatus(mtkFeedFrameDone, sequence+1, 0)
				case "truncated":
					return encodeMTKFeedFrame(mtkFeedFrameDone, sequence, nil)
				case "negative DONE":
					return boardRebootStatus(mtkFeedFrameDone, sequence, 1)
				case "ERROR":
					return boardRebootStatus(mtkFeedFrameError, sequence, 0)
				}
				return nil
			}
			if name == "write error" {
				p.writeError = errBoardConnectAgain
			}
			err := rebootBoardMTKResident(context.Background(), p.client(), p.hello, io.Discard)
			var unconfirmed *boardRebootOnlyUnconfirmedError
			if !errors.As(err, &unconfirmed) || len(p.writes) != 1 || p.writes[0].Type != mtkFeedFrameRebootNormal {
				t.Fatal(p.writes, err)
			}
		})
	}
}
