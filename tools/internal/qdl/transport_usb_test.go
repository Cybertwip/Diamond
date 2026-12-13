//go:build libusb && cgo && (linux || darwin || windows)

// SPDX-License-Identifier: BSD-3-Clause
package qdl

import (
	"context"
	"errors"
	"testing"
	"time"
)

func TestUSBZLPWaitsAcrossPollsWithoutResubmitting(t *testing.T) {
	ctx, cancel := context.WithTimeout(context.Background(), 2*time.Minute)
	defer cancel()
	var transport usbTransport
	var submissions, polls int
	submit := func(ms uint32) error {
		submissions++
		if ms < 119000 || ms > 120000 {
			t.Fatalf("ZLP timeout = %d ms, want remaining two-minute write deadline", ms)
		}
		return nil
	}
	poll := func() (bool, error) {
		polls++
		return polls >= 4, nil
	}
	if err := transport.sendZLP(ctx, submit, poll, func() { t.Fatal("cancelled pending ZLP") }); err != nil {
		t.Fatal(err)
	}
	if submissions != 1 || polls != 4 {
		t.Fatalf("submissions = %d, polls = %d", submissions, polls)
	}
}

func TestUSBZLPCancelDrainsCompletion(t *testing.T) {
	for _, want := range []error{context.Canceled, ErrTransportClosed, ErrDeviceNotFound} {
		t.Run(want.Error(), func(t *testing.T) {
			ctx, cancel := context.WithCancel(context.Background())
			defer cancel()
			var transport usbTransport
			var submissions, polls, cancels int
			submit := func(uint32) error {
				submissions++
				return nil
			}
			poll := func() (bool, error) {
				polls++
				if polls == 1 {
					switch want {
					case context.Canceled:
						cancel()
					case ErrTransportClosed:
						transport.closing.Store(true)
					default:
						return false, want
					}
				}
				return polls >= 3, nil
			}
			err := transport.sendZLP(ctx, submit, poll, func() { cancels++ })
			if !errors.Is(err, want) || submissions != 1 || cancels != 1 || polls != 3 {
				t.Fatalf("err = %v, submissions = %d, cancels = %d, polls = %d", err, submissions, cancels, polls)
			}
		})
	}
}

func TestUSBZLPDoesNotStartAfterWriteDeadline(t *testing.T) {
	ctx, cancel := context.WithDeadline(context.Background(), time.Now().Add(-time.Second))
	defer cancel()
	var transport usbTransport
	submit := func(uint32) error {
		t.Fatal("submitted an expired transfer")
		return nil
	}
	if err := transport.sendZLP(ctx, submit, nil, nil); !errors.Is(err, context.DeadlineExceeded) {
		t.Fatalf("expired ZLP: %v", err)
	}
}

func TestUSBZLPSubmitFailureDoesNotWaitForCallback(t *testing.T) {
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	var transport usbTransport
	submit := func(ms uint32) error {
		if ms == 0 || ms > 5000 {
			t.Fatalf("ZLP timeout %d ms exceeds the write deadline", ms)
		}
		return ErrDeviceNotFound
	}
	if err := transport.sendZLP(ctx, submit, nil, nil); !errors.Is(err, ErrDeviceNotFound) {
		t.Fatalf("ZLP submit: %v", err)
	}
}

func TestUSBPacketBoundaryWaitsForBufferedRemainder(t *testing.T) {
	for _, ended := range []bool{false, true} {
		// No handle is needed: both reads are served from a buffered packet.
		// A Sahara header read must not hide the boundary of its remainder.
		transport := &usbTransport{readBuffer: []byte("abcdef"), bufferEndsTransfer: ended}
		buffer := make([]byte, 3)
		if n, err := transport.Read(context.Background(), buffer); err != nil || n != 3 || string(buffer) != "abc" {
			t.Fatalf("first read: n=%d data=%q err=%v", n, buffer, err)
		}
		if transport.LastReadEndedTransfer() {
			t.Fatal("boundary reported while packet bytes remained")
		}
		if n, err := transport.Read(context.Background(), buffer); err != nil || n != 3 || string(buffer) != "def" {
			t.Fatalf("remainder read: n=%d data=%q err=%v", n, buffer, err)
		}
		if transport.LastReadEndedTransfer() != ended {
			t.Fatalf("boundary = %t, want %t", transport.LastReadEndedTransfer(), ended)
		}
	}
}
