// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package main

import (
	"context"
	"encoding/binary"
	"errors"
	"io"
	"os"
	"path/filepath"
	"strconv"
	"syscall"
	"time"
)

const j13Root = "/sys/kernel/j13_fido/"
const modePath = "/run/diamond-usb-"

func joinet() bool { return state("/run/diamond-j13-initramfs") == "joinet-j13" }

// The dashboard requests the initial handoff. Start and Stop use the same
// supervisor, which releases serial and any shared SD card before loading HID.
func j13Action() (string, string) {
	if !joinet() || state(modePath+"vault-available") != "enabled" || state(modePath+"vault-ready") != "1" || state(modePath+"switching") != "" {
		return "", ""
	}
	switch state(modePath + "mode-state") {
	case "vault":
		return "standard", "Stop USB key"
	case "standard", "charge", "debug", "pc", "hid", "error":
		return "vault", "Start USB key"
	}
	return "", ""
}

func askMode(root, mode string) error {
	token := state(root + "attachment")
	if _, err := strconv.ParseUint(token, 10, 64); err != nil || (mode != "standard" && mode != "vault") {
		return storage
	}
	f, err := os.CreateTemp(filepath.Dir(root), ".vault-choice-")
	if err != nil {
		return err
	}
	defer os.Remove(f.Name())
	_, err = f.WriteString(token + " " + mode + "\n")
	closeErr := f.Close()
	if err != nil {
		return err
	}
	if closeErr != nil {
		return closeErr
	}
	return os.Rename(f.Name(), root+"mode-request")
}

// Each epoch is allocated by SET_CONFIGURATION. A physical disconnect
// invalidates the epoch, including during a touch prompt or partial message.
type j13Port struct {
	root     string
	epoch    uint32
	closed   chan struct{}
	features chan featureEvent
	deadline time.Time
}

func j13Epoch(root string) uint32 {
	b, err := os.ReadFile(root + "session")
	if err != nil || len(b) != 4 {
		return 0
	}
	return binary.LittleEndian.Uint32(b)
}

func (p *j13Port) attached() bool {
	return p.epoch != 0 && j13Epoch(p.root) == p.epoch
}

func (p *j13Port) Close() error                       { close(p.closed); return nil }
func (p *j13Port) SetWriteDeadline(t time.Time) error { p.deadline = t; return nil }

func (p *j13Port) Read(out []byte) (int, error) {
	if len(out) < 64 {
		return 0, io.ErrShortBuffer
	}
	for {
		data, err := os.ReadFile(p.root + "packet")
		if err != nil {
			return 0, err
		}
		if len(data) == 16 && binary.LittleEndian.Uint32(data) == p.epoch {
			ev := featureEvent{round: binary.LittleEndian.Uint32(data[4:])}
			copy(ev.packet[:], data[8:])
			select {
			case p.features <- ev:
			case <-p.closed:
				return 0, io.EOF
			}
			continue
		}
		if len(data) != 0 {
			if len(data) != 68 || binary.LittleEndian.Uint32(data) != p.epoch {
				return 0, io.ErrUnexpectedEOF
			}
			return copy(out, data[4:]), nil
		}
		select {
		case <-p.closed:
			return 0, io.EOF
		case <-time.After(6 * time.Millisecond):
		}
	}
}

func (p *j13Port) Write(in []byte) (int, error) {
	if len(in) != 64 {
		return 0, io.ErrShortWrite
	}
	var data [68]byte
	binary.LittleEndian.PutUint32(data[:], p.epoch)
	copy(data[4:], in)
	for {
		// Older J13 drivers return EAGAIN between reports but don't signal
		// EPOLLOUT on USB completion. File.Write may otherwise park inside
		// the Go poller before our retry or deadline check can run.
		fd, err := syscall.Open(p.root+"packet", syscall.O_WRONLY|syscall.O_NOFOLLOW|syscall.O_CLOEXEC|syscall.O_NONBLOCK, 0)
		if err != nil {
			return 0, err
		}
		n, err := syscall.Write(fd, data[:])
		syscall.Close(fd)
		if !errors.Is(err, syscall.EAGAIN) && !errors.Is(err, syscall.EINTR) {
			if err != nil {
				return 0, err
			}
			if n != len(data) {
				return 0, io.ErrShortWrite
			}
			return len(in), nil
		}
		if time.Now().After(p.deadline) {
			return 0, os.ErrDeadlineExceeded
		}
		select {
		case <-p.closed:
			return 0, io.ErrClosedPipe
		case <-time.After(time.Millisecond):
		}
	}
}

// Linux 3.4 needs the reply ready when GET_REPORT arrives on EP0.
// Send the four response reports and their terminator as one transaction.
func (p *j13Port) respond(round uint32, otp *slot) error {
	data := binary.LittleEndian.AppendUint32(nil, p.epoch)
	data = binary.LittleEndian.AppendUint32(data, round)
	for otp.reply != nil {
		b := otp.get()
		data = append(data, b[:]...)
	}
	if len(data) != 8 && len(data) != 48 {
		return io.ErrShortWrite
	}
	f, err := os.OpenFile(p.root+"packet", os.O_WRONLY|syscall.O_NOFOLLOW, 0)
	if err != nil {
		return err
	}
	defer f.Close()
	_, err = f.Write(data)
	clear(data)
	return err
}

func j13USB(ctx context.Context, s store, input <-chan []byte, notify func(string)) {
	path := modePath + "vault-ready"
	if err := os.WriteFile(path, []byte("1"), 0600); err != nil {
		notify("ERROR")
		return
	}
	defer os.Remove(path)
	for {
		select {
		case <-ctx.Done():
			return
		case <-time.After(250 * time.Millisecond):
			if state(modePath+"mode-state") != "vault" {
				continue
			}
			p := &j13Port{root: j13Root, epoch: j13Epoch(j13Root), closed: make(chan struct{}), features: make(chan featureEvent, 16)}
			if p.epoch != 0 {
				serve(ctx, s, p, input, p.attached, notify)
			}
		}
	}
}
