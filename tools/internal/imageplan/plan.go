// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
// Package imageplan computes logical image plans, not device addresses or I/O.
package imageplan

import (
	"crypto/sha256"
	"errors"
	"fmt"
	"io"
)

const BlockBytes = 1024 * 1024
const GroupBytes = 64 * BlockBytes

type Manifest struct {
	Size   uint64
	Digest [32]byte
	Blocks [][32]byte
}

type Range struct{ Offset, Length uint64 }
type Plan struct {
	Ranges         []Range
	Bytes          uint64
	UnchangedBytes uint64
	BaselineKnown  bool
}

// Hash consumes exactly size bytes of an immutable, ordinary image stream.
func Hash(r io.Reader, size uint64) (Manifest, error) {
	var m Manifest
	if size == 0 || size > 2*1024*1024*1024 {
		return m, errors.New("invalid image length")
	}
	m.Size = size
	buf := make([]byte, BlockBytes)
	h := sha256.New()
	for offset := uint64(0); offset < size; {
		n := min(uint64(BlockBytes), size-offset)
		if _, err := io.ReadFull(r, buf[:int(n)]); err != nil {
			return Manifest{}, fmt.Errorf("incomplete image: %w", err)
		}
		b := buf[:int(n)]
		_, _ = h.Write(b)
		m.Blocks = append(m.Blocks, sha256.Sum256(b))
		offset += n
	}
	var extra [1]byte
	if n, err := io.ReadFull(r, extra[:]); n != 0 || err != io.EOF {
		return Manifest{}, errors.New("image exceeds declared length or failed final read")
	}
	copy(m.Digest[:], h.Sum(nil))
	return m, nil
}

func valid(m Manifest) bool {
	return m.Size > 0 && m.Size <= 2*1024*1024*1024 && uint64(len(m.Blocks)) == (m.Size+BlockBytes-1)/BlockBytes
}

// Compare requires identical geometry for callers comparing fixed-size images.
func Compare(desired Manifest, baseline *Manifest) (Plan, error) {
	if baseline != nil && baseline.Size != desired.Size {
		return Plan{}, errors.New("baseline geometry differs")
	}
	return CompareUpdate(desired, baseline)
}

// CompareUpdate also handles growing or shrinking images. Only equal-length
// blocks at the same offset can match. A nil baseline selects the full image.
// The caller must independently verify storage before accepting the result.
func CompareUpdate(desired Manifest, baseline *Manifest) (Plan, error) {
	var p Plan
	if !valid(desired) {
		return p, errors.New("invalid desired manifest")
	}
	if baseline != nil {
		if !valid(*baseline) {
			return p, errors.New("invalid baseline manifest")
		}
		p.BaselineKnown = true
	}
	for i, digest := range desired.Blocks {
		offset := uint64(i) * BlockBytes
		length := min(uint64(BlockBytes), desired.Size-offset)
		if baseline != nil && offset < baseline.Size && length == min(uint64(BlockBytes), baseline.Size-offset) && baseline.Blocks[i] == digest {
			p.UnchangedBytes += length
			continue
		}
		p.Bytes += length
		last := len(p.Ranges) - 1
		if last >= 0 && p.Ranges[last].Offset+p.Ranges[last].Length == offset && p.Ranges[last].Length+length <= GroupBytes {
			p.Ranges[last].Length += length
		} else {
			p.Ranges = append(p.Ranges, Range{offset, length})
		}
	}
	if baseline != nil && baseline.Size == desired.Size && (p.Bytes == 0) != (baseline.Digest == desired.Digest) {
		return Plan{}, errors.New("inconsistent whole-image digest")
	}
	return p, nil
}
