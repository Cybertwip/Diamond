// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package main

import (
	"encoding/binary"
	"errors"
	"io"
	"os"
	"syscall"
)

// An older kernel can't mount metadata_csum_seed. Do not try to repair,
// downgrade, or replay a journal on a card from another Diamond system.
func cleanCard(path string) error {
	f, err := os.OpenFile(path, os.O_RDONLY|syscall.O_NOFOLLOW, 0)
	if err != nil {
		return err
	}
	defer f.Close()
	var sb [128]byte
	if _, err := f.ReadAt(sb[:], 1024); err != nil {
		return err
	}
	if binary.LittleEndian.Uint16(sb[56:]) != 0xef53 {
		return errors.New("expected an ext4 Diamond SD card")
	}
	if binary.LittleEndian.Uint16(sb[58:]) != 1 || binary.LittleEndian.Uint32(sb[96:])&4 != 0 {
		return errors.New("SD card requires a filesystem check")
	}
	return nil
}

// Accept the single FAT32 partition created by share_disk::format_new, or
// a FAT32 volume without an MBR. The label can change on the computer.
func checkFAT32(f io.ReaderAt, size int64) error {
	bad := errors.New("invalid public FAT32 image")
	if size <= 0 || size%512 != 0 {
		return bad
	}
	var b [512]byte
	if _, err := f.ReadAt(b[:], 0); err != nil {
		return err
	}
	u16 := func(i int) uint64 { return uint64(binary.LittleEndian.Uint16(b[i:])) }
	u32 := func(i int) uint64 { return uint64(binary.LittleEndian.Uint32(b[i:])) }
	limit := uint64(size / 512)
	if string(b[82:90]) != "FAT32   " || u16(11) != 512 {
		if u16(510) != 0xaa55 || (b[450] != 0x0b && b[450] != 0x0c) || u32(454) == 0 || u32(454)+u32(458) > limit {
			return bad
		}
		for _, c := range b[462:510] {
			if c != 0 {
				return bad
			}
		}
		limit = u32(458)
		if _, err := f.ReadAt(b[:], int64(u32(454))*512); err != nil {
			return err
		}
	}
	step, fats, reserved, sectors, fat := uint64(b[13]), uint64(b[16]), u16(14), u32(32), u32(36)
	data := reserved + fats*fat
	if u16(510) != 0xaa55 || string(b[82:90]) != "FAT32   " || u16(11) != 512 ||
		step == 0 || step > 128 || step&(step-1) != 0 || fats < 1 || fats > 2 || reserved == 0 ||
		fat == 0 || sectors <= data || sectors > limit {
		return bad
	}
	clusters := (sectors - data) / step
	if clusters < 65525 || clusters >= 0x0ffffff5 || clusters+2 > fat*128 || u32(44) < 2 || u32(44) >= clusters+2 {
		return bad
	}
	return nil
}

func publicImage(root string, write bool) (string, error) {
	dir, err := os.Lstat(root + "/storage")
	if err != nil || !dir.IsDir() {
		return "", errors.New("missing public SD directory")
	}
	path := root + "/storage/share.img"
	image, err := os.Lstat(path)
	if err != nil || !image.Mode().IsRegular() || image.Sys().(*syscall.Stat_t).Nlink != 1 {
		return "", errors.New("missing or invalid public SD image")
	}
	mode := os.O_RDONLY
	if write {
		mode = os.O_RDWR
	}
	f, err := os.OpenFile(path, mode|syscall.O_NOFOLLOW, 0)
	if err != nil {
		return "", err
	}
	defer f.Close()
	info, err := f.Stat()
	if err != nil || !os.SameFile(info, image) {
		return "", errors.New("public SD image changed")
	}
	if err := checkFAT32(f, info.Size()); err != nil {
		return "", err
	}
	return path, nil
}
