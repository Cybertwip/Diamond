// SPDX-License-Identifier: BSD-3-Clause
// Copyright (c) 2016-2017, Linaro Ltd.
// Copyright (c) 2026, Cybertwip contributors.

package qdl

import (
	"context"
	"encoding/binary"
	"errors"
	"fmt"
	"io"
	"os"
	"time"
)

const (
	saharaHello         = 1
	saharaHelloResponse = 2
	saharaRead32        = 3
	saharaEndImage      = 4
	saharaDone          = 5
	saharaDoneResponse  = 6
	saharaRead64        = 0x12
	saharaImageID       = 13
	maxSaharaRequest    = 64 * 1024 * 1024
)

// SaharaOptions controls the single-programmer EHOSTDL (image 13) handshake.
// AllowDonePending enables the upstream single-image old-chip quirk: certain
// programmers report DONE status 0 even though they have entered Firehose.
type SaharaOptions struct {
	Timeout          time.Duration
	AllowDonePending bool
	Logf             func(string, ...any)
}

// ValidateProgrammer checks local programmer availability without USB access.
// Only the target can authenticate its OEM signature or hardware compatibility.
func ValidateProgrammer(path string) error {
	f, err := os.Open(path)
	if err != nil {
		return fmt.Errorf("programmer: %w", err)
	}
	defer f.Close()
	st, err := f.Stat()
	if err != nil {
		return err
	}
	if !st.Mode().IsRegular() || st.Size() == 0 {
		return errors.New("programmer must be a nonempty regular file")
	}
	return nil
}

func saharaPacket(command uint32, words ...uint32) []byte {
	b := make([]byte, 8+4*len(words))
	binary.LittleEndian.PutUint32(b, command)
	binary.LittleEndian.PutUint32(b[4:], uint32(len(b)))
	for i, v := range words {
		binary.LittleEndian.PutUint32(b[8+4*i:], v)
	}
	return b
}

func readSahara(ctx context.Context, w *wire) (uint32, []byte, error) {
	packetCtx, cancel := context.WithTimeout(ctx, w.duration())
	defer cancel()
	header, err := w.exact(packetCtx, 8)
	if err != nil {
		return 0, nil, err
	}
	command := binary.LittleEndian.Uint32(header)
	length := binary.LittleEndian.Uint32(header[4:])
	if length < 8 || length > 4096 {
		return 0, nil, fmt.Errorf("invalid Sahara packet length %d", length)
	}
	body, err := w.exact(packetCtx, int(length)-8)
	return command, body, err
}

// UploadProgrammer serves the requested ELF/MBN bytes through Sahara. It checks
// every target-requested image ID/range before accessing or sending file data.
// It does not silently assume that a timeout means Firehose is already running;
// callers with an already-running programmer should explicitly skip this step.
func UploadProgrammer(ctx context.Context, t Transport, path string, options SaharaOptions) error {
	if err := ValidateProgrammer(path); err != nil {
		return err
	}
	f, err := os.Open(path)
	if err != nil {
		return err
	}
	defer f.Close()
	st, err := f.Stat()
	if err != nil {
		return err
	}
	size := uint64(st.Size())
	w := &wire{t: t, timeout: options.Timeout}
	hello, requested, ended := false, false, false
	for packets := 0; packets < 1000000; packets++ {
		if err := ctx.Err(); err != nil {
			return err
		}
		command, b, err := readSahara(ctx, w)
		if err != nil {
			return fmt.Errorf("Sahara receive: %w", err)
		}
		word := func(i int) uint32 { return binary.LittleEndian.Uint32(b[i*4:]) }
		switch command {
		case saharaHello:
			if len(b) != 40 {
				return errors.New("invalid Sahara HELLO length")
			}
			if word(0) < 1 || word(1) > 2 || word(1) > word(0) {
				return fmt.Errorf("unsupported Sahara version %d (minimum %d)", word(0), word(1))
			}
			if word(3) != 0 {
				return fmt.Errorf("Sahara mode %d cannot upload a programmer; image transfer mode is required", word(3))
			}
			if hello || ended {
				return errors.New("unexpected repeated Sahara HELLO")
			}
			version := uint32(2)
			if word(0) < version {
				version = word(0)
			}
			if err := w.write(ctx, saharaPacket(saharaHelloResponse, version, 1, 0, 0, 0, 0, 0, 0, 0, 0)); err != nil {
				return err
			}
			hello = true
			if options.Logf != nil {
				options.Logf("Sahara version %d; uploading %s (%d bytes)", version, path, size)
			}
		case saharaRead32, saharaRead64:
			if !hello || ended {
				return errors.New("Sahara image request in invalid state")
			}
			var id, offset, count uint64
			if command == saharaRead32 {
				if len(b) != 12 {
					return errors.New("invalid Sahara READ_DATA length")
				}
				id, offset, count = uint64(word(0)), uint64(word(1)), uint64(word(2))
			} else {
				if len(b) != 24 {
					return errors.New("invalid Sahara READ_DATA64 length")
				}
				id, offset, count = binary.LittleEndian.Uint64(b), binary.LittleEndian.Uint64(b[8:]), binary.LittleEndian.Uint64(b[16:])
			}
			if id != saharaImageID {
				return fmt.Errorf("Sahara requested image %d; this core port supports one EHOSTDL programmer (image 13)", id)
			}
			if count == 0 || count > maxSaharaRequest || offset > size || count > size-offset {
				return fmt.Errorf("invalid Sahara image range offset=%d length=%d size=%d", offset, count, size)
			}
			buf := make([]byte, int(count))
			if n, err := f.ReadAt(buf, int64(offset)); n != len(buf) || (err != nil && !errors.Is(err, io.EOF)) {
				if err == nil {
					err = io.ErrUnexpectedEOF
				}
				return fmt.Errorf("programmer changed or read failed at offset %d: %w", offset, err)
			}
			if err := w.write(ctx, buf); err != nil {
				return fmt.Errorf("Sahara image write: %w", err)
			}
			requested = true
		case saharaEndImage:
			if len(b) != 8 {
				return errors.New("invalid Sahara END_OF_IMAGE length")
			}
			if !hello || ended || word(0) != saharaImageID {
				return errors.New("Sahara END_OF_IMAGE in invalid state or for unexpected image")
			}
			if word(1) != 0 {
				return fmt.Errorf("Sahara rejected the programmer: status 0x%x (%s)", word(1), saharaStatus(word(1)))
			}
			if !requested {
				return errors.New("Sahara completed image without requesting programmer bytes")
			}
			if err := w.write(ctx, saharaPacket(saharaDone)); err != nil {
				return err
			}
			ended = true
		case saharaDoneResponse:
			if len(b) != 4 || !ended {
				return errors.New("invalid or unexpected Sahara DONE_RESPONSE")
			}
			if word(0) == 1 || (word(0) == 0 && options.AllowDonePending) {
				return nil
			}
			if word(0) == 0 {
				return errors.New("Sahara requests additional images; enable the single-image DONE-pending quirk only for a compatible programmer")
			}
			return fmt.Errorf("invalid Sahara DONE status %d", word(0))
		default:
			return fmt.Errorf("unsupported Sahara command 0x%x", command)
		}
	}
	return errors.New("Sahara packet limit exceeded")
}

func saharaStatus(status uint32) string {
	switch status {
	case 0x06:
		return "unexpected image ID"
	case 0x09:
		return "invalid image type"
	case 0x14:
		return "invalid ELF header"
	case 0x21:
		return "hash table authentication failed"
	case 0x22:
		return "ELF segment hash verification failed"
	case 0x23:
		return "missing image hash table"
	case 0x24:
		return "target initialization failed"
	case 0x2b:
		return "authentication initialization failed"
	default:
		return "target reported an image/protocol error"
	}
}
