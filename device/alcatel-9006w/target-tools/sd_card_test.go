// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package main

import (
	"os"
	"path/filepath"
	"strings"
	"testing"
)

func TestSDCardVolumes(t *testing.T) {
	block := t.TempDir()
	put := func(name, value string) {
		path := filepath.Join(block, "mmcblk1", name)
		if err := os.MkdirAll(filepath.Dir(path), 0755); err != nil {
			t.Fatal(err)
		}
		if err := os.WriteFile(path, []byte(value+"\n"), 0644); err != nil {
			t.Fatal(err)
		}
	}
	put("device/type", "MMC")
	put("diskseq", "6")
	if _, v := sdVolumes(block); len(v) != 0 {
		t.Fatal("accepted eMMC")
	}
	put("device/type", "SD")
	if seq, v := sdVolumes(block); seq != "6" || strings.Join(v, ",") != "mmcblk1" {
		t.Fatal(seq, v)
	}
	put("mmcblk1p1/partition", "1")
	put("mmcblk1p2/partition", "2")
	put("diskseq", "7")
	if seq, v := sdVolumes(block); seq != "7" || strings.Join(v, ",") != "mmcblk1p1,mmcblk1p2" {
		t.Fatal(seq, v)
	}
}
