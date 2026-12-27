// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package main

import (
	"bytes"
	"crypto/sha256"
	"encoding/binary"
	"encoding/hex"
	"errors"
	"fmt"
	"path/filepath"
)

func requireWorkerImage(worker string, o boardOptions) error {
	if o.imagePath == "" {
		return fmt.Errorf("j36-ultra %s requires --image FILE", worker)
	}
	if o.packageDir != "" {
		return fmt.Errorf("j36-ultra %s uses --image FILE only. Omit --package", worker)
	}
	return nil
}

// Both standalone workers are J36 boot images. Neither the image nor its
// sidecar may choose a partition, memory layout or USB programmer.
func prepareRAM64(root string, o boardOptions) (*boardFlashPlan, error) {
	if o.board != "j36-ultra" || o.action != "diamond" || (o.worker != "ram64" && o.worker != "dram") {
		return nil, errors.New("RAM64 requires the J36 BOOTIMG target")
	}
	if err := requireWorkerImage(o.worker, o); err != nil {
		return nil, err
	}
	path, err := filepath.Abs(o.imagePath)
	if err != nil {
		return nil, err
	}
	image, info, err := readBoardFile(path, int64(j36UltraScatterBootImageSize))
	if err != nil {
		return nil, fmt.Errorf("--image: %w", err)
	}
	want, err := readSidecar(path)
	if err != nil {
		return nil, fmt.Errorf("J36 worker checksum: %w", err)
	}
	digest := sha256.Sum256(image)
	if hex.EncodeToString(digest[:]) != want {
		return nil, errors.New("J36 worker SHA-256 mismatch")
	}
	size := uint64(len(image))
	if err := validateBoardBoot(path, size, o.board); err != nil {
		return nil, err
	}
	if err := validateRAM64(image, o.worker); err != nil {
		return nil, err
	}

	const name = "MVIIFlash.bin"
	loader := filepath.Join(boardSupportDir(root, o.board, name), name)
	pin, err := readSidecar(loader)
	if err != nil {
		return nil, fmt.Errorf("J36 programmer unavailable, run make tools: %w", err)
	}
	actual, _, err := hashBoardFile(loader, 16<<20)
	if err != nil {
		return nil, err
	}
	if actual != pin {
		return nil, errors.New("J36 programmer checksum mismatch")
	}
	p := &boardFlashPlan{options: o, root: root, directory: filepath.Dir(path), image: path, imageInfo: info,
		bytes: size, imageHash: want, capacity: j36UltraScatterBootImageSize, files: map[string]string{path: want, loader: pin},
		backupBase: filepath.Join(root, "firmware", "backups", o.board)}
	p.selected = boardImageRecord{Filename: "boot.img", Partition: "BOOTIMG", SectorSize: 512, SizeBytes: size, SHA256: want,
		StartSector: j36UltraScatterBootImageOffset / 512, PartitionSectors: j36UltraScatterBootImageSize / 512}
	p.release = boardRelease{Board: o.board, Role: o.worker, Architecture: 32, KernelArch: "arm",
		Images: map[string]boardImageRecord{o.action: p.selected}}
	p.release.Loader.Filename, p.release.Loader.Kind, p.release.Loader.SHA256 = name, "mvii-feed", pin
	return p.finishPlan(loader)
}

func validateRAM64(image []byte, kind string) error {
	marker := map[string]string{"ram64": "R64BASE1", "dram": "R64HYP16"}[kind]
	invalid := fmt.Errorf("expected a matching J36 %s USB boot image", kind)
	if marker == "" || len(image) < 2560+72 {
		return invalid
	}
	word := func(at int) uint32 { return binary.LittleEndian.Uint32(image[at:]) }
	kernel, rd := uint64(word(8)), uint64(word(16))
	at := 2048 + alignUp(kernel, 2048)
	if string(image[:8]) != "ANDROID!" || word(12) != 0x80008000 || word(20) != 0x84000000 ||
		word(24) != 0 || word(32) != 0x80000100 || word(36) != 2048 || word(40) != 0 ||
		string(bytes.TrimRight(image[48:64], "\x00")) != "j36-ultra" ||
		string(bytes.TrimRight(image[64:576], "\x00")) != "rdinit=/init ram64" ||
		kernel < 512+72 || kernel >= 512+0x8000 || rd < 1024 || rd > 0xb0000 ||
		at+alignUp(rd, 2048) != uint64(len(image)) || at+rd+1024 != uint64(len(image)) {
		return invalid
	}
	for _, part := range []struct {
		start int
		size  uint64
		label string
	}{{2048, kernel, "KERNEL"}, {int(at), rd, "ROOTFS"}} {
		i := part.start
		if word(i) != 0x58881688 || uint64(word(i+4))+512 != part.size ||
			string(bytes.TrimRight(image[i+8:i+40], "\x00")) != part.label {
			return invalid
		}
	}
	const start = 2560
	entry := image[start : start+72]
	if string(entry[12:20]) != marker || word(start+36) != 0x016f2818 ||
		word(start+40) != 0 || uint64(word(start+44))+512 != kernel ||
		string(entry[48:56]) != "RAM64v1\x01" || word(start+56) != 1061027840 ||
		string(entry[60:72]) != "CDC1PK01SMP2" {
		return invalid
	}
	return nil
}
