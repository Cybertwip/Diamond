// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package main

import (
	"os"
	"path/filepath"
	"reflect"
	"testing"
)

func TestUSBVolumesRequireUSBAncestorAndPreferPartitions(t *testing.T) {
	block := t.TempDir()
	for disk, bus := range map[string]string{"sda": "scsi", "sdb": "usb", "sdc": "usb"} {
		dir := filepath.Join(block, disk)
		if err := os.MkdirAll(filepath.Join(dir, "device"), 0700); err != nil {
			t.Fatal(err)
		}
		if err := os.Symlink("/sys/bus/"+bus, filepath.Join(dir, "subsystem")); err != nil {
			t.Fatal(err)
		}
		if err := os.WriteFile(filepath.Join(dir, "diskseq"), []byte("12\n"), 0600); err != nil {
			t.Fatal(err)
		}
	}
	part := filepath.Join(block, "sdb", "sdb1")
	if err := os.Mkdir(part, 0700); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(filepath.Join(part, "partition"), []byte("1\n"), 0600); err != nil {
		t.Fatal(err)
	}
	want := map[string]string{"sdb1": "12", "sdc": "12"}
	if got := usbDisks(block); !reflect.DeepEqual(got, want) {
		t.Fatalf("USB disks = %v, want %v", got, want)
	}
}
