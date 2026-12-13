// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package main

import (
	"bytes"
	"compress/gzip"
	"crypto/sha256"
	"encoding/binary"
	"encoding/hex"
	"errors"
	"fmt"
	"io"
	"os"
	"strconv"
	"strings"
)

const boardVerityBlock = uint64(4096)
const boardVerityMiB = uint64(1024 * 1024)
const boardVerityMax = 2048 * boardVerityMiB

// Read only the bounded, deterministic newc archive in the paired Android boot
// image. No extraction to disk or execution of image contents is performed.
func boardReadVerityPin(path, pinPath string) (map[string]string, error) {
	f, err := os.Open(path)
	if err != nil {
		return nil, err
	}
	defer f.Close()
	var h [48]byte
	if _, err = io.ReadFull(f, h[:]); err != nil {
		return nil, err
	}
	page := uint64(binary.LittleEndian.Uint32(h[36:40]))
	kernel := uint64(binary.LittleEndian.Uint32(h[8:12]))
	ram := uint64(binary.LittleEndian.Uint32(h[16:20]))
	if string(h[:8]) != "ANDROID!" || page < 2048 || page > 16384 || page&(page-1) != 0 || kernel == 0 || ram == 0 || ram > 64*boardVerityMiB {
		return nil, errors.New("invalid paired boot ramdisk geometry")
	}
	off := page + (kernel+page-1)/page*page
	z, err := gzip.NewReader(io.NewSectionReader(f, int64(off), int64(ram)))
	if err != nil {
		return nil, fmt.Errorf("read paired boot ramdisk: %w", err)
	}
	defer z.Close()
	const maxArchive = 128 * 1024 * 1024
	archive, err := io.ReadAll(io.LimitReader(z, maxArchive+1))
	if err != nil {
		return nil, err
	}
	if len(archive) > maxArchive {
		return nil, errors.New("paired boot ramdisk exceeds verification limit")
	}
	var config []byte
	trailer := false
	for pos := 0; pos < len(archive); {
		if len(archive)-pos < 110 || string(archive[pos:pos+6]) != "070701" {
			return nil, errors.New("invalid paired boot cpio header")
		}
		mode, e1 := strconv.ParseUint(string(archive[pos+14:pos+22]), 16, 32)
		size, e2 := strconv.ParseUint(string(archive[pos+54:pos+62]), 16, 32)
		namesize, e3 := strconv.ParseUint(string(archive[pos+94:pos+102]), 16, 32)
		if e1 != nil || e2 != nil || e3 != nil || namesize == 0 || namesize > 4096 || namesize > uint64(len(archive)-pos-110) {
			return nil, errors.New("invalid paired boot cpio extent")
		}
		start := pos + 110
		end := start + int(namesize)
		if archive[end-1] != 0 || bytes.IndexByte(archive[start:end-1], 0) >= 0 {
			return nil, errors.New("invalid cpio name")
		}
		name := string(archive[start : end-1])
		dataStart := (end + 3) &^ 3
		if dataStart > len(archive) || size > uint64(len(archive)-dataStart) {
			return nil, errors.New("truncated paired boot cpio data")
		}
		dataEnd := dataStart + int(size)
		pos = (dataEnd + 3) &^ 3
		if pos > len(archive) {
			return nil, errors.New("truncated cpio alignment")
		}
		if name == "TRAILER!!!" {
			if size != 0 {
				return nil, errors.New("invalid cpio trailer")
			}
			trailer = true
			for _, b := range archive[pos:] {
				if b != 0 {
					return nil, errors.New("unexpected data after cpio trailer")
				}
			}
			break
		}
		if name == diamondImages.pin || name == legacyImages.pin {
			if name != pinPath || config != nil || mode&0170000 != 0100000 || size == 0 || size > 2048 {
				return nil, errors.New("invalid or duplicate boot-pinned apps config")
			}
			config = archive[dataStart:dataEnd]
		}
	}
	if !trailer || config == nil {
		return nil, errors.New("paired boot does not contain the apps verity configuration")
	}
	values := map[string]string{}
	for _, line := range strings.Split(strings.TrimSuffix(string(config), "\n"), "\n") {
		k, v, ok := strings.Cut(line, "=")
		if !ok || k == "" || v == "" || strings.Contains(v, "=") || values[k] != "" {
			return nil, errors.New("malformed or duplicate boot-pinned apps config")
		}
		values[k] = v
	}
	return values, nil
}

func boardVerityHash(salt, data []byte) [32]byte {
	h := sha256.New()
	h.Write(salt)
	h.Write(data)
	var result [32]byte
	h.Sum(result[:0])
	return result
}
func boardVerityDigest(value string) ([]byte, error) {
	b, e := hex.DecodeString(value)
	if e != nil || len(b) != 32 || value != strings.ToLower(value) {
		return nil, errors.New("invalid boot-pinned SHA-256 digest or salt")
	}
	return b, nil
}

func boardTreeEnd(blocks uint64) uint64 {
	total := blocks
	for blocks > 1 {
		blocks = (blocks + 127) / 128
		total += blocks
	}
	return total * boardVerityBlock
}

func boardSealedAppsBytes(blocks uint64) uint64 {
	return alignUp(boardTreeEnd(blocks), boardVerityMiB)
}

// Verify the complete dm-verity v1 SHA-256 tree, including zero padding, before
// the normal flash plan is authorized. The boot-pinned root is authoritative.
func boardVerifySealedApps(image io.ReaderAt, imageBytes, blocks uint64, uuid []byte, start, sectors uint64, fields map[string]string) error {
	if len(fields) != 10 || fields["board"] != "alcatel-pixi7" || fields["architecture"] != "arm" || fields["start_sector"] != strconv.FormatUint(start, 10) || fields["num_sectors"] != strconv.FormatUint(sectors, 10) || fields["verity_data_blocks"] != strconv.FormatUint(blocks, 10) || blocks < 2 || blocks > boardVerityMax/boardVerityBlock || sectors > boardVerityMax/512 || imageBytes > sectors*512 {
		return errors.New("apps verity geometry differs from paired boot config")
	}
	if len(uuid) != 16 || bytes.Equal(uuid, make([]byte, 16)) || fields["filesystem_uuid"] != fmt.Sprintf("%x-%x-%x-%x-%x", uuid[:4], uuid[4:6], uuid[6:8], uuid[8:10], uuid[10:]) {
		return errors.New("apps filesystem UUID differs from paired boot config")
	}
	for _, key := range []string{"release_id", "manifest_sha256"} {
		if _, err := boardVerityDigest(fields[key]); err != nil {
			return err
		}
	}
	root, err := boardVerityDigest(fields["verity_root_hash"])
	if err != nil {
		return err
	}
	salt, err := boardVerityDigest(fields["verity_salt"])
	if err != nil {
		return err
	}
	treeEnd := boardTreeEnd(blocks)
	if imageBytes != boardSealedAppsBytes(blocks) || imageBytes > boardVerityMax {
		return errors.New("apps verity hash tree or alignment size differs from image")
	}
	// Data digests fit in 16 MiB at the maximum supported image size.
	hashes := make([][32]byte, int(blocks))
	buf := make([]byte, boardVerityBlock)
	for i := range hashes {
		if _, err := image.ReadAt(buf, int64(i)*int64(boardVerityBlock)); err != nil {
			return err
		}
		hashes[i] = boardVerityHash(salt, buf)
	}
	offset := treeEnd
	var expected [4096]byte
	for len(hashes) > 1 {
		count := (len(hashes) + 127) / 128
		offset -= uint64(count) * boardVerityBlock
		next := make([][32]byte, count)
		for i := range next {
			clear(expected[:])
			for j := 0; j < 128 && i*128+j < len(hashes); j++ {
				copy(expected[j*32:(j+1)*32], hashes[i*128+j][:])
			}
			if _, err := image.ReadAt(buf, int64(offset)+int64(i)*int64(boardVerityBlock)); err != nil {
				return err
			}
			if !bytes.Equal(buf, expected[:]) {
				return fmt.Errorf("apps verity hash tree mismatch at block %d", offset/boardVerityBlock+uint64(i))
			}
			next[i] = boardVerityHash(salt, buf)
		}
		hashes = next
	}
	if offset != blocks*boardVerityBlock || !bytes.Equal(hashes[0][:], root) {
		return errors.New("apps verity root differs from paired boot config")
	}
	for off := treeEnd; off < imageBytes; off += boardVerityBlock {
		if _, err := image.ReadAt(buf, int64(off)); err != nil {
			return err
		}
		for _, b := range buf {
			if b != 0 {
				return errors.New("nonzero apps flash alignment padding")
			}
		}
	}
	return nil
}
