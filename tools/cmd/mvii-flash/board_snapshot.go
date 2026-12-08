// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package main

import (
	"crypto/sha256"
	"encoding/hex"
	"errors"
	"fmt"
	"io"
	"os"
	"path/filepath"
	"powerengine/deployment/internal/qdl"
)

// Copy the exact confirmed bytes before device access. Package publication may
// replace the source directory while USB is waiting, but never these files.
func (p *boardFlashPlan) snapshot() (*boardFlashPlan, func(), error) {
	directory, err := os.MkdirTemp("", "diamond-flash-")
	if err != nil {
		return nil, func() {}, err
	}
	cleanup := func() { _ = os.RemoveAll(directory) }
	fail := func(err error) (*boardFlashPlan, func(), error) { cleanup(); return nil, func() {}, err }
	result := *p
	result.directory = directory
	result.files = map[string]string{}
	copyFile := func(source, name, expected string, max uint64) (string, os.FileInfo, error) {
		info, err := os.Lstat(source)
		if err != nil {
			return "", nil, err
		}
		if !info.Mode().IsRegular() || info.Size() <= 0 || uint64(info.Size()) > max {
			return "", nil, errors.New("confirmed input is no longer a bounded regular file")
		}
		input, err := os.Open(source)
		if err != nil {
			return "", nil, err
		}
		defer input.Close()
		actual, err := input.Stat()
		if err != nil {
			return "", nil, err
		}
		if !os.SameFile(info, actual) {
			return "", nil, errors.New("confirmed input changed before snapshot")
		}
		path := filepath.Join(directory, name)
		output, err := os.OpenFile(path, os.O_WRONLY|os.O_CREATE|os.O_EXCL, 0600)
		if err != nil {
			return "", nil, err
		}
		digest := sha256.New()
		n, copyErr := io.Copy(io.MultiWriter(output, digest), io.LimitReader(input, int64(max)+1))
		closeErr := output.Close()
		if copyErr != nil {
			return "", nil, copyErr
		}
		if closeErr != nil {
			return "", nil, closeErr
		}
		if n != info.Size() || hex.EncodeToString(digest.Sum(nil)) != expected {
			return "", nil, fmt.Errorf("%s changed after confirmation; no device was opened", name)
		}
		if err := os.Chmod(path, 0400); err != nil {
			return "", nil, err
		}
		info, err = os.Stat(path)
		if err != nil {
			return "", nil, err
		}
		result.files[path] = expected
		return path, info, nil
	}
	result.image, result.imageInfo, err = copyFile(p.image, p.selected.Filename, p.imageHash, p.capacity)
	if err != nil {
		return fail(err)
	}
	source := p.payload
	if p.options.board == "alcatel-pixi7" {
		source = p.programmer
	}
	loader, _, err := copyFile(source, p.release.Loader.Filename, p.release.Loader.SHA256, 16*1024*1024)
	if err != nil {
		return fail(err)
	}
	if p.options.board == "j36-ultra" {
		result.payload = loader
	} else {
		result.programmer = loader
		// Only this internally generated single program operation reaches qdl.
		xml := fmt.Sprintf("<?xml version=\"1.0\"?><data><program SECTOR_SIZE_IN_BYTES=\"512\" file_sector_offset=\"0\" filename=\"%s\" label=\"%s\" num_partition_sectors=\"%d\" physical_partition_number=\"0\" start_sector=\"%d\" sparse=\"false\"/></data>\n", p.selected.Filename, p.selected.Partition, p.bytes/512, p.selected.StartSector)
		descriptor := filepath.Join(directory, "program.xml")
		if err := os.WriteFile(descriptor, []byte(xml), 0400); err != nil {
			return fail(err)
		}
		result.qualcomm, err = qdl.LoadPlan([]string{descriptor}, nil)
		if err != nil {
			return fail(err)
		}
		if len(result.qualcomm.Operations) != 1 || result.qualcomm.Operations[0].Kind != "program" {
			return fail(errors.New("internal board descriptor is invalid"))
		}
	}
	return &result, cleanup, nil
}
