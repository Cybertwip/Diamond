//go:build libusb && cgo && (linux || darwin || windows)

// SPDX-License-Identifier: BSD-3-Clause
package qdl

import (
	"context"
	"testing"
)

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
