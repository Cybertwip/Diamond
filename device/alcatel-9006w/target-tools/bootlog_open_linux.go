//go:build linux

// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package main

import (
	"errors"
	"os"
	"regexp"
	"syscall"
)

var bootlogBlockName = regexp.MustCompile(`^mmcblk[0-9]+(?:p[0-9]+)?$`)

func openBootlogBlock(name string, major, minor uint64) (bootlogBlock, error) {
	if !bootlogBlockName.MatchString(name) {
		return nil, errors.New("refused non-eMMC diagnostic device name")
	}
	// O_RDONLY is deliberate. NOFOLLOW/NONBLOCK prevent a substituted symlink
	// or FIFO from changing the intended block-device operation.
	fd, err := syscall.Open("/dev/"+name, syscall.O_RDONLY|syscall.O_CLOEXEC|syscall.O_NOFOLLOW|syscall.O_NONBLOCK, 0)
	if err != nil {
		return nil, err
	}
	file := os.NewFile(uintptr(fd), "/dev/"+name)
	info, err := file.Stat()
	if err != nil {
		file.Close()
		return nil, err
	}
	if info.Mode()&os.ModeDevice == 0 || info.Mode()&os.ModeCharDevice != 0 {
		file.Close()
		return nil, errors.New("diagnostic node is not a block device")
	}
	metadata, ok := info.Sys().(*syscall.Stat_t)
	if !ok {
		file.Close()
		return nil, errors.New("block device identity is unavailable")
	}
	device := uint64(metadata.Rdev)
	actualMajor := (device>>8)&0xfff | (device>>32)&0xfffff000
	actualMinor := device&0xff | (device>>12)&0xffffff00
	if major != actualMajor || minor != actualMinor {
		file.Close()
		return nil, errors.New("opened block device differs from verified sysfs identity")
	}
	return file, nil
}
