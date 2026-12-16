// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package main

import (
	"bytes"
	"context"
	"crypto/sha256"
	"encoding/binary"
	"errors"
	"fmt"
	"io"
	"os"
	"path/filepath"

	"powerengine/deployment/internal/imageplan"
)

// One sector-aligned record, located independently of either image's length.
// Header: magic, target fingerprint, image size, block size/count, image SHA.
// Then block SHA-256s, zero padding and a SHA-256 covering all preceding bytes.
const hashListMagic = "DIAMOND-HASH-v1\x00"
const hashListHeader = 96

type boardHashSlot struct {
	sector, length, maxImage uint64
	target                   [sha256.Size]byte
}

func (p *boardFlashPlan) hashListSlot() (boardHashSlot, bool) {
	var slot boardHashSlot
	r := p.selected
	if (p.options.action != "apps" && p.options.action != "diamond") ||
		r.SectorSize != 512 || r.PhysicalPartition != 0 || r.PartitionSectors > ^uint64(0)/512 ||
		r.StartSector > ^uint64(0)-r.PartitionSectors {
		return slot, false
	}
	end := r.PartitionSectors * 512
	if p.options.board == "alcatel-pixi7" && p.options.action == "diamond" {
		// Older receipts omit the reservation. Never use the persistent log.
		if end <= alcatelBootLogTailBytes {
			return slot, false
		}
		end -= alcatelBootLogTailBytes
	}
	blocks := (min(end, 2<<30) + imageplan.BlockBytes - 1) / imageplan.BlockBytes
	size := (hashListHeader + (blocks+1)*sha256.Size + 511) &^ 511
	if end <= size || p.bytes == 0 || p.bytes%512 != 0 || p.bytes > end-size {
		return slot, false
	}
	slot.sector = r.StartSector + (end-size)/512
	slot.length = size
	slot.maxImage = min(end-size, 2<<30)
	slot.target = sha256.Sum256([]byte(fmt.Sprintf("%s/%s/%s/%d/%d/%d/%d/%d",
		p.options.board, p.options.action, r.Partition, r.PhysicalPartition, r.StartSector,
		r.PartitionSectors, r.SectorSize, slot.sector)))
	return slot, true
}

func (s boardHashSlot) marker() []byte {
	// Invalidate the first sector before changing any image bytes. The target
	// tag remains recognizable even if a later program operation is interrupted.
	b := make([]byte, 512)
	copy(b, hashListMagic)
	copy(b[16:48], s.target[:])
	return b
}

func (s boardHashSlot) encode(m imageplan.Manifest) []byte {
	b := make([]byte, s.length)
	copy(b, s.marker())
	binary.LittleEndian.PutUint64(b[48:], m.Size)
	binary.LittleEndian.PutUint32(b[56:], imageplan.BlockBytes)
	binary.LittleEndian.PutUint32(b[60:], uint32(len(m.Blocks)))
	copy(b[64:96], m.Digest[:])
	for i, hash := range m.Blocks {
		copy(b[hashListHeader+i*sha256.Size:], hash[:])
	}
	check := sha256.Sum256(b[:len(b)-sha256.Size])
	copy(b[len(b)-sha256.Size:], check[:])
	return b
}

// An unrecognized tail might contain OEM data. Only blank storage and our
// own tagged records can be written. No address comes from the device record.
func (s boardHashSlot) decode(b []byte) (baseline *imageplan.Manifest, writable bool) {
	if uint64(len(b)) != s.length || len(b) < 512 {
		return nil, false
	}
	if bytes.Equal(b, make([]byte, len(b))) || bytes.Equal(b, bytes.Repeat([]byte{0xff}, len(b))) {
		return nil, true
	}
	if string(b[:16]) != hashListMagic || !bytes.Equal(b[16:48], s.target[:]) {
		return nil, false
	}
	end := len(b) - sha256.Size
	check := sha256.Sum256(b[:end])
	size := binary.LittleEndian.Uint64(b[48:])
	count := uint64(binary.LittleEndian.Uint32(b[60:]))
	if !bytes.Equal(b[end:], check[:]) || size == 0 || size > s.maxImage || size%512 != 0 ||
		binary.LittleEndian.Uint32(b[56:]) != imageplan.BlockBytes ||
		count != (size+imageplan.BlockBytes-1)/imageplan.BlockBytes || hashListHeader+count*sha256.Size > uint64(end) {
		return nil, true
	}
	m := &imageplan.Manifest{Size: size, Blocks: make([][sha256.Size]byte, count)}
	copy(m.Digest[:], b[64:96])
	for i := range m.Blocks {
		copy(m.Blocks[i][:], b[hashListHeader+i*sha256.Size:])
	}
	return m, true
}

func (p *boardFlashPlan) hashSplashBackup(path string) error {
	f, err := os.Open(path)
	if err != nil {
		return err
	}
	defer f.Close()
	m, err := imageplan.Hash(io.LimitReader(f, int64(p.bytes)), p.bytes)
	if err == nil {
		p.splashBaseline = &m
	}
	return err
}

type boardUpdate struct {
	imageplan.Plan
	slot     boardHashSlot
	previous *imageplan.Manifest
	publish  bool
}

func (p *boardFlashPlan) planUpdate(out io.Writer, read func(boardHashSlot) ([]byte, error)) (boardUpdate, error) {
	var u boardUpdate
	baseline := p.splashBaseline
	if slot, ok := p.hashListSlot(); ok {
		data, err := read(slot)
		if err != nil {
			return u, fmt.Errorf("read Diamond hash list: %w", err)
		}
		if uint64(len(data)) != slot.length {
			return u, errors.New("short Diamond hash list read")
		}
		var writable bool
		baseline, writable = slot.decode(data)
		if !writable {
			fmt.Fprintln(out, "Partition tail contains other data. Preserving it and writing the full image.")
		} else {
			u.slot = slot
			u.previous = baseline
			// A forced full write must still retire any existing list. Otherwise
			// a later flash without readback could skip blocks using stale hashes.
			if p.options.noPreRead {
				baseline = nil
			}
			u.publish = baseline == nil || baseline.Size != p.bytes || baseline.Digest != p.manifest.Digest
		}
	}
	plan, err := imageplan.CompareUpdate(p.manifest, baseline)
	if err != nil && baseline != nil {
		// A well-framed but inconsistent list cannot justify skipping data.
		plan, err = imageplan.CompareUpdate(p.manifest, nil)
		u.publish = u.previous != nil
	}
	if err != nil {
		return u, err
	}
	u.Plan = plan
	if p.options.noPreRead {
		fmt.Fprintln(out, "Skipping block comparison. Writing the full image.")
	} else if u.publish && !plan.BaselineKnown {
		fmt.Fprintln(out, "No valid Diamond hash list. Writing the full image.")
	}
	fmt.Fprintf(out, "Image plan: %d bytes to write in %d ranges, %d bytes unchanged.\n", plan.Bytes, len(plan.Ranges), plan.UnchangedBytes)
	return u, nil
}

var errBoardImageMismatch = errors.New("image readback does not match")

type programHashList func(file *os.File, length uint64, final bool) error

// Retire the old list before changing image bytes. Only publish a new list
// after verifying the complete result, including skipped ranges.
func (u boardUpdate) apply(ctx context.Context, p *boardFlashPlan, out io.Writer, image func() error, program programHashList) error {
	if err := ctx.Err(); err != nil {
		return err
	}
	if u.previous != nil && u.Bytes != 0 {
		if err := u.writeList(ctx, u.slot.marker(), false, program); err != nil {
			return fmt.Errorf("invalidate previous hash list before image write: %w", err)
		}
	}
	if err := image(); err != nil {
		if u.previous != nil && u.Bytes == 0 && errors.Is(err, errBoardImageMismatch) {
			// A different writer may have changed the image underneath the list.
			// Only a definitive mismatch permits this, never a transport failure.
			if invalidateErr := u.writeList(ctx, u.slot.marker(), false, program); invalidateErr != nil {
				return fmt.Errorf("%w (invalidating stale hash list failed: %v)", err, invalidateErr)
			}
			return fmt.Errorf("%w. Stale hash list cleared. Run again for a full write", err)
		}
		return err
	}
	if u.publish && p.options.verifyWrite() {
		if err := u.writeList(ctx, u.slot.encode(p.manifest), true, program); err != nil {
			return fmt.Errorf("image verified, final hash list transaction: %w", err)
		}
		fmt.Fprintln(out, "Saved Diamond hash list.")
	} else if u.Bytes == 0 && u.previous != nil && p.options.board == "j36-ultra" && p.options.reboot {
		// Older J36 loaders require a FINISH transaction to reboot. With no
		// image ranges to write, re-send the existing list unchanged.
		return u.writeList(ctx, u.slot.encode(*u.previous), true, program)
	}
	return nil
}

// Both transports stage metadata like the authorized image. Keep the file
// private and immutable for the lifetime of each program operation.
func (u boardUpdate) writeList(ctx context.Context, data []byte, final bool, program programHashList) error {
	if err := ctx.Err(); err != nil {
		return err
	}
	if u.slot.length == 0 || (len(data) != 512 && uint64(len(data)) != u.slot.length) {
		return errors.New("invalid hash list extent")
	}
	dir, err := os.MkdirTemp("", "diamond-hash-")
	if err != nil {
		return err
	}
	defer os.RemoveAll(dir)
	path := filepath.Join(dir, "blocks.bin")
	if err := os.WriteFile(path, data, 0400); err != nil {
		return err
	}
	file, err := os.Open(path)
	if err != nil {
		return err
	}
	defer file.Close()
	return program(file, uint64(len(data)), final)
}
