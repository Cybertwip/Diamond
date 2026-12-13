// SPDX-License-Identifier: BSD-3-Clause
// Copyright (c) 2026, Cybertwip contributors.

package qdl

import (
	"context"
	"errors"
	"fmt"
	"io"
	"time"
)

const maxWireBuffer = 2 * 1024 * 1024

type wire struct {
	t                     Transport
	pending               []byte
	timeout               time.Duration
	lastReadEndedTransfer bool
	readBytes             uint64
}

func (w *wire) duration() time.Duration {
	if w.timeout > 0 {
		return w.timeout
	}
	return 30 * time.Second
}

func (w *wire) readMore(ctx context.Context) error {
	if err := ctx.Err(); err != nil {
		return err
	}
	if len(w.pending) >= maxWireBuffer {
		return errors.New("protocol receive buffer exceeded 2 MiB")
	}
	buf := make([]byte, 1024*1024)
	readctx, cancel := context.WithTimeout(ctx, w.duration())
	defer cancel()
	n, err := w.t.Read(readctx, buf)
	w.lastReadEndedTransfer = false
	if framed, ok := w.t.(interface{ LastReadEndedTransfer() bool }); ok {
		w.lastReadEndedTransfer = framed.LastReadEndedTransfer()
	}
	if n < 0 || n > len(buf) {
		return fmt.Errorf("invalid transport read length %d", n)
	}
	if n > 0 {
		w.readBytes += uint64(n)
		if len(w.pending)+n > maxWireBuffer {
			return errors.New("protocol receive buffer exceeded 2 MiB")
		}
		w.pending = append(w.pending, buf[:n]...)
		// EOF with data is legal for stream transports; use the data first.
		if err == nil || errors.Is(err, io.EOF) {
			return nil
		}
	}
	if err != nil {
		return err
	}
	return io.ErrNoProgress
}

func (w *wire) exact(ctx context.Context, n int) ([]byte, error) {
	if n < 0 || n > maxWireBuffer {
		return nil, errors.New("invalid protocol read length")
	}
	for len(w.pending) < n {
		// In Sahara, leave bytes beyond this packet with the transport. That
		// preserves an immediately following Firehose banner for the next
		// session even when both arrive in a single USB bulk transfer.
		buf := make([]byte, n-len(w.pending))
		readCtx, cancel := context.WithTimeout(ctx, w.duration())
		got, err := w.t.Read(readCtx, buf)
		cancel()
		if got < 0 || got > len(buf) {
			return nil, errors.New("invalid exact-read transport length")
		}
		w.pending = append(w.pending, buf[:got]...)
		if err != nil && !(errors.Is(err, io.EOF) && len(w.pending) >= n) {
			return nil, err
		}
		if got == 0 {
			return nil, io.ErrNoProgress
		}
	}
	b := append([]byte(nil), w.pending[:n]...)
	w.pending = w.pending[n:]
	return b, nil
}

func (w *wire) write(ctx context.Context, b []byte) error {
	_, err := w.writeTimed(ctx, b, w.duration())
	return err
}

// Count partial USB writes even on error. These bytes reached the transport,
// but only the programmer's final ACK can confirm the range.
func (w *wire) writeTimed(ctx context.Context, b []byte, timeout time.Duration) (int, error) {
	writeCtx, cancel := context.WithTimeout(ctx, timeout)
	defer cancel()
	written := 0
	for len(b) > 0 {
		if err := writeCtx.Err(); err != nil {
			return written, err
		}
		n, err := w.t.Write(writeCtx, b)
		if n < 0 || n > len(b) {
			return written, fmt.Errorf("invalid transport write length %d", n)
		}
		written += n
		b = b[n:]
		if err != nil {
			return written, err
		}
		if n == 0 {
			return written, io.ErrNoProgress
		}
	}
	return written, nil
}
