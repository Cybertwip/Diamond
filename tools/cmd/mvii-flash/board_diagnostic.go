// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package main

import (
	"crypto/sha256"
	"encoding/binary"
	"encoding/hex"
	"errors"
	"io"
	"os"
)

// Recovery carries the measured original kernel and QCDT. Verify those exact
// embedded components as well as the complete image checksum before USB access.
func validateDiagnosticBootComponents(path string, release boardRelease) error {
	f, err := os.Open(path)
	if err != nil {
		return err
	}
	defer f.Close()
	header := make([]byte, 48)
	if _, err := io.ReadFull(f, header); err != nil {
		return err
	}
	page := uint64(binary.LittleEndian.Uint32(header[36:40]))
	kernel := uint64(binary.LittleEndian.Uint32(header[8:12]))
	ramdisk := uint64(binary.LittleEndian.Uint32(header[16:20]))
	second := uint64(binary.LittleEndian.Uint32(header[24:28]))
	dt := uint64(binary.LittleEndian.Uint32(header[40:44]))
	if kernel == 0 || dt == 0 || second != 0 {
		return errors.New("diagnostic boot requires the original kernel and separate QCDT, without a second-stage image")
	}
	for _, component := range []struct {
		offset, size uint64
		expected     string
	}{
		{page, kernel, release.Kernel.ImageSHA256},
		{page + alignUp(kernel, page) + alignUp(ramdisk, page), dt, release.Kernel.DeviceTreeSHA256},
	} {
		hash := sha256.New()
		if n, err := io.Copy(hash, io.NewSectionReader(f, int64(component.offset), int64(component.size))); err != nil || uint64(n) != component.size {
			return errors.New("diagnostic kernel or QCDT is truncated")
		}
		if hex.EncodeToString(hash.Sum(nil)) != component.expected {
			return errors.New("diagnostic boot kernel or QCDT differs from its recorded stock components")
		}
	}
	return nil
}
