// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package main

import (
	"bytes"
	"encoding/binary"
	"os"
	"testing"

	"diamond/sdcheck"
)

func TestCleanCard(t *testing.T) {
	path := t.TempDir() + "/fixture"
	var raw [2048]byte
	for _, tc := range []struct {
		magic, state uint16
		incompat     uint32
		want         error
	}{
		{0xef53, 1, 0x22c2, nil},                    // modern metadata checksum seed
		{0xef53, 0, 0x22c2, sdcheck.ErrUnavailable}, // checker missing
		{0xef53, 2, 0x22c2, sdcheck.ErrRepair},
		{0xef53, 3, 0x22c2, sdcheck.ErrRepair},
		{0xef53, 1, 0x22c6, sdcheck.ErrJournal},
		{0xef53, 0, 0x22c6, sdcheck.ErrJournal},
		{0, 1, 0, sdcheck.ErrNotExt},
	} {
		binary.LittleEndian.PutUint16(raw[1080:], tc.magic)
		binary.LittleEndian.PutUint16(raw[1082:], tc.state)
		binary.LittleEndian.PutUint32(raw[1120:], tc.incompat)
		if err := os.WriteFile(path, raw[:], 0600); err != nil {
			t.Fatal(err)
		}
		var check sdcheck.Guard
		if err := check.Check(path, t.TempDir()); err != tc.want {
			t.Fatalf("%+v: %v", tc, err)
		}
	}
}

func TestPublicImageBoundaries(t *testing.T) {
	const start = 2048
	const sectors = 79872
	const size = (start + sectors) * 512
	data := make([]byte, (start+1)*512)
	data[450] = 12
	binary.LittleEndian.PutUint32(data[454:], start)
	binary.LittleEndian.PutUint32(data[458:], sectors)
	binary.LittleEndian.PutUint16(data[510:], 0xaa55)
	boot := data[start*512:]
	binary.LittleEndian.PutUint16(boot[11:], 512)
	boot[13], boot[14], boot[16] = 1, 32, 2
	binary.LittleEndian.PutUint32(boot[32:], sectors)
	binary.LittleEndian.PutUint32(boot[36:], 624)
	binary.LittleEndian.PutUint32(boot[44:], 2)
	copy(boot[71:], "VIRTUA     FAT32   ")
	binary.LittleEndian.PutUint16(boot[510:], 0xaa55)
	if err := checkFAT32(bytes.NewReader(data), size); err != nil {
		t.Fatal(err)
	}
	if err := checkFAT32(bytes.NewReader(boot), sectors*512); err != nil {
		t.Fatal(err)
	}
	if checkFAT32(bytes.NewReader(data), size-512) == nil {
		t.Fatal("partition exceeds disk")
	}
	for _, at := range []int{450, 466, 510, start*512 + 13, start*512 + 39, start*512 + 47, start*512 + 82, start*512 + 510} {
		data[at] ^= 255
		if checkFAT32(bytes.NewReader(data), size) == nil {
			t.Fatalf("accepted bad field at %d", at)
		}
		data[at] ^= 255
	}
	root := t.TempDir()
	if err := os.Mkdir(root+"/storage", 0700); err != nil {
		t.Fatal(err)
	}
	image := root + "/storage/share.img"
	if err := os.WriteFile(image, data, 0600); err != nil {
		t.Fatal(err)
	}
	if err := os.Truncate(image, size); err != nil {
		t.Fatal(err)
	}
	for _, rw := range []bool{false, true} {
		if got, err := publicImage(root, rw); err != nil || got != image {
			t.Fatalf("invalid selection %q %v", got, err)
		}
	}
	if err := os.Rename(image, root+"/other"); err != nil {
		t.Fatal(err)
	}
	if err := os.Symlink(root+"/other", image); err != nil {
		t.Fatal(err)
	}
	if _, err := publicImage(root, true); err == nil {
		t.Fatal("followed a link")
	}
	if err := os.Remove(image); err != nil {
		t.Fatal(err)
	}
	if err := os.Link(root+"/other", image); err != nil {
		t.Fatal(err)
	}
	if _, err := publicImage(root, true); err == nil {
		t.Fatal("shared a multiply linked image")
	}
}
