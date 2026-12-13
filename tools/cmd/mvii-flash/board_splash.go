// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package main

import (
	"bytes"
	"context"
	"crypto/sha256"
	"encoding/binary"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"os"
	"path/filepath"
	"strings"
)

// Geometry and raw format are specific to the captured 9006W HX8279A aboot.
// The live GPT and this exact aboot hash must agree before any splash write.
const alcatelSplashStart uint64 = 4915200
const alcatelSplashSectors uint64 = 16384
const alcatelSplashImageBytes uint64 = 512 + 600*1024*3
const alcatelSplashAbootSHA256 = "e6c9f7d46e9202279e6086c65109037a4132537423ec7c62021432a4c9639d79"

var alcatelSplashAboot = boardImageRecord{Partition: "aboot", StartSector: 396384, PartitionSectors: 2048, SectorSize: 512}

func validateBoardSplash(path string, size uint64, board string) error {
	data, _, err := readBoardFile(path, 2*1024*1024)
	if err != nil {
		return err
	}
	if uint64(len(data)) != size || len(data) < 512 || size%512 != 0 {
		return errors.New("splash image length is invalid")
	}
	if board == "alcatel-pixi7" {
		if size != alcatelSplashImageBytes || string(data[:8]) != "SPLASH!!" ||
			binary.LittleEndian.Uint32(data[8:12]) != 600 || binary.LittleEndian.Uint32(data[12:16]) != 1024 ||
			!bytes.Equal(data[16:512], make([]byte, 496)) {
			return errors.New("expected the captured 9006W 600x1024 BGR24 raw SPLASH!! image, not RLE or an Android boot image")
		}
		return nil
	}
	if board != "j36-ultra" || binary.LittleEndian.Uint32(data[:4]) != 0x58881688 ||
		!bytes.Equal(data[8:40], append([]byte{'L', 'K'}, make([]byte, 30)...)) {
		return errors.New("expected a J36 preloader-loadable LK image")
	}
	n := uint64(binary.LittleEndian.Uint32(data[4:8]))
	if n == 0 || n > 0x80000 || size != (512+n+511)/512*512 ||
		!bytes.Equal(data[40:512], bytes.Repeat([]byte{0xff}, 472)) ||
		!bytes.Equal(data[512+n:], make([]byte, size-512-n)) {
		return errors.New("LK header, payload load budget or sector padding is invalid")
	}
	return nil
}

// Retain the complete original partition outside the temporary flash snapshot.
// No storage write is allowed if reading, syncing or verifying this backup fails.
func saveBoardSplashBackup(ctx context.Context, p *boardFlashPlan, out io.Writer,
	read func(io.Writer) error) (string, error) {
	if err := ctx.Err(); err != nil {
		return "", err
	}
	if p.backupBase == "" || p.capacity == 0 || p.capacity > 8*1024*1024 {
		return "", errors.New("splash backup destination or partition size is invalid")
	}
	// Remember the first existing ancestor. Sync every newly created directory
	// entry, including the parent's entry for the unique backup directory.
	durableStop := filepath.Clean(p.backupBase)
	for {
		info, e := os.Stat(durableStop)
		if e == nil {
			if !info.IsDir() {
				return "", errors.New("backup ancestor is not a directory")
			}
			break
		}
		if !os.IsNotExist(e) {
			return "", e
		}
		next := filepath.Dir(durableStop)
		if next == durableStop {
			return "", e
		}
		durableStop = next
	}
	if err := os.MkdirAll(p.backupBase, 0700); err != nil {
		return "", err
	}
	dir, err := os.MkdirTemp(p.backupBase, "splash-original-")
	if err != nil {
		return "", err
	}
	path := filepath.Join(dir, "original.bin.partial")
	f, err := os.OpenFile(path, os.O_WRONLY|os.O_CREATE|os.O_EXCL, 0600)
	if err != nil {
		return "", err
	}
	h := sha256.New()
	w := &boundedSplashBackup{writer: io.MultiWriter(f, h), remaining: p.capacity}
	readErr := read(w)
	if readErr == nil && w.remaining != 0 {
		readErr = errors.New("original partition backup is truncated")
	}
	if readErr == nil {
		readErr = ctx.Err()
	}
	if readErr == nil {
		readErr = f.Sync()
	}
	closeErr := f.Close()
	if readErr == nil {
		readErr = closeErr
	}
	if readErr != nil {
		return "", fmt.Errorf("original splash backup failed; partial retained at %s; no image write requested: %w", path, readErr)
	}
	digest := hex.EncodeToString(h.Sum(nil))
	actual, info, err := hashBoardFile(path, p.capacity)
	if err != nil || actual != digest || uint64(info.Size()) != p.capacity {
		return "", fmt.Errorf("original splash backup could not be verified at %s; no image write requested", path)
	}
	final := filepath.Join(dir, "original.bin")
	if err := os.Rename(path, final); err != nil {
		return "", err
	}
	record := map[string]any{"schema": "diamond.splash-backup.v1", "board": p.options.board,
		"partition": p.selected.Partition, "start_sector": p.selected.StartSector,
		"num_sectors": p.selected.PartitionSectors, "sector_size": 512,
		"physical_partition": 0, "filename": "original.bin", "size_bytes": p.capacity,
		"sha256": digest, "planned_image_sha256": p.imageHash, "complete": true,
		"meaning": "original partition saved before image write; this receipt does not claim that the subsequent write succeeded"}
	metadata, err := json.MarshalIndent(record, "", "  ")
	if err != nil {
		return "", err
	}
	metadata = append(metadata, '\n')
	r, err := os.OpenFile(filepath.Join(dir, "backup.json"), os.O_WRONLY|os.O_CREATE|os.O_EXCL, 0600)
	if err != nil {
		return "", err
	}
	_, err = r.Write(metadata)
	if err == nil {
		err = r.Sync()
	}
	closeErr = r.Close()
	if err == nil {
		err = closeErr
	}
	if err != nil {
		return "", err
	}
	for current := dir; ; current = filepath.Dir(current) {
		parent, e := os.Open(current)
		if e != nil {
			return "", e
		}
		e = parent.Sync()
		_ = parent.Close()
		if e != nil {
			return "", e
		}
		if current == durableStop {
			break
		}
		if filepath.Dir(current) == current {
			return "", errors.New("backup ancestor changed during sync")
		}
	}
	fmt.Fprintf(out, "Original %s partition saved: %s\nBackup SHA-256: %s\n", p.selected.Partition, final, digest)
	return final, nil
}

type boundedSplashBackup struct {
	writer    io.Writer
	remaining uint64
}

func (w *boundedSplashBackup) Write(b []byte) (int, error) {
	if uint64(len(b)) > w.remaining {
		return 0, errors.New("original partition backup exceeds its validated length")
	}
	n, err := w.writer.Write(b)
	if n < 0 || n > len(b) {
		return 0, errors.New("invalid backup write count")
	}
	w.remaining -= uint64(n)
	return n, err
}

func validateJ36SplashPartitions(parts []mtkLivePartition) error {
	matches := 0
	for _, part := range parts {
		name := strings.ToUpper(part.Name)
		if name != "UBOOT" && name != "LK" {
			continue
		}
		matches++
		if !strings.HasPrefix(part.Source, "PMT@0x") || part.Offset != j36UltraScatterLKOffset || part.Size != j36UltraScatterLKSize {
			return errors.New("J36 splash requires a live named PMT confirming UBOOT; scatter/MBR guesses or different geometry cannot authorize an LK write")
		}
	}
	if matches != 1 {
		return errors.New("J36 splash requires exactly one live named UBOOT/LK partition")
	}
	for i, a := range parts {
		if a.Size == 0 || a.Offset > ^uint64(0)-a.Size {
			return errors.New("invalid live PMT partition bounds")
		}
		for _, b := range parts[i+1:] {
			if b.Size == 0 || b.Offset > ^uint64(0)-b.Size {
				return errors.New("invalid live PMT partition bounds")
			}
			if a.Offset < b.Offset+b.Size && b.Offset < a.Offset+a.Size {
				return errors.New("live PMT partitions overlap")
			}
		}
	}
	return nil
}

func prepareJ36SplashWrite(ctx context.Context, p *boardFlashPlan, client *mtkSerialClient, seq uint32, out io.Writer) (uint32, error) {
	if err := ctx.Err(); err != nil {
		return seq, err
	}
	parts, seq, err := client.readMTKFeedLivePartitions(seq)
	if err != nil {
		return seq, err
	}
	if err := validateJ36SplashPartitions(parts); err != nil {
		return seq, err
	}
	backup, err := saveBoardSplashBackup(ctx, p, out, func(w io.Writer) error {
		for offset := uint64(0); offset < p.capacity; offset += 64 * 1024 {
			if err := ctx.Err(); err != nil {
				return err
			}
			n := min(uint64(64*1024), p.capacity-offset)
			var data []byte
			var e error
			data, seq, e = client.readMTKFeedBytes(seq, p.selected.StartSector*512+offset, uint32(n), mtkLegacyEMMCPartUser, "original UBOOT backup")
			if e != nil {
				return e
			}
			if uint64(len(data)) != n {
				return errors.New("short original UBOOT read")
			}
			if _, e = w.Write(data); e != nil {
				return e
			}
		}
		return nil
	})
	if err != nil {
		return seq, err
	}
	return seq, p.hashSplashBackup(backup)
}

func prepareAlcatelSplashWrite(ctx context.Context, p *boardFlashPlan, session boardQualcommSession, out io.Writer) error {
	h := sha256.New()
	count := &boundedSplashBackup{writer: h, remaining: alcatelSplashAboot.PartitionSectors * 512}
	if err := session.Read(ctx, 0, alcatelSplashAboot.StartSector, alcatelSplashAboot.PartitionSectors, 512, count); err != nil {
		return err
	}
	if count.remaining != 0 || hex.EncodeToString(h.Sum(nil)) != alcatelSplashAbootSHA256 {
		return errors.New("live aboot differs from the inspected 9006W splash parser; no image write requested")
	}
	backup, err := saveBoardSplashBackup(ctx, p, out, func(w io.Writer) error {
		return session.Read(ctx, 0, p.selected.StartSector, p.selected.PartitionSectors, 512, w)
	})
	if err != nil {
		return err
	}
	// evidence(9) confirms this header in the complete original partition.
	// Check the actual current backup too, so an unexpected installed format
	// cannot be overwritten merely because the partition and aboot match.
	if err := validateAlcatelSplashBackup(backup); err != nil {
		return fmt.Errorf("original backup retained at %s; no image write requested: %w", backup, err)
	}
	if err := ctx.Err(); err != nil {
		return err
	}
	return p.hashSplashBackup(backup)
}

func validateAlcatelSplashBackup(path string) error {
	data, _, err := readBoardFile(path, int64(alcatelSplashSectors*512))
	if err != nil {
		return err
	}
	if uint64(len(data)) != alcatelSplashSectors*512 || string(data[:8]) != "SPLASH!!" ||
		binary.LittleEndian.Uint32(data[8:12]) != 600 || binary.LittleEndian.Uint32(data[12:16]) != 1024 ||
		binary.LittleEndian.Uint32(data[16:20]) != 0 || !bytes.Equal(data[24:512], make([]byte, 488)) {
		return errors.New("current splash does not match the captured 600x1024 raw OEM header")
	}
	blocks := binary.LittleEndian.Uint32(data[20:24])
	if blocks != 0 && blocks != uint32((alcatelSplashImageBytes-512)/512) {
		return errors.New("current splash has unrecognized payload metadata")
	}
	return nil
}
