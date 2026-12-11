// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
//go:build linux

package main

import (
	"os"
	"path/filepath"
	"testing"
)

func TestWifiModemIsolation(t *testing.T) {
	for _, tc := range []struct {
		name, kind, contents string
		mode                 os.FileMode
		markerType           string
		enabled, bad         bool
	}{
		{"absent", "emmc", "", 0600, "absent", false, false},
		{"private persistent marker", "emmc", "", 0600, "file", true, false},
		{"nonempty", "emmc", "x", 0600, "file", false, true},
		{"public", "emmc", "", 0644, "file", false, true},
		{"read only marker", "emmc", "", 0400, "file", false, true},
		{"volatile storage", "tmpfs", "", 0600, "file", false, true},
		{"missing storage receipt", "", "", 0600, "file", false, true},
		{"symlink", "emmc", "", 0600, "link", false, true},
		{"directory", "emmc", "", 0600, "directory", false, true},
	} {
		t.Run(tc.name, func(t *testing.T) {
			root := t.TempDir()
			marker := filepath.Join(root, "marker")
			storage := filepath.Join(root, "storage")
			if tc.kind != "" {
				if err := os.WriteFile(storage, []byte(tc.kind+"\n"), 0600); err != nil {
					t.Fatal(err)
				}
			}
			switch tc.markerType {
			case "file":
				if err := os.WriteFile(marker, []byte(tc.contents), tc.mode); err != nil {
					t.Fatal(err)
				}
				if err := os.Chmod(marker, tc.mode); err != nil {
					t.Fatal(err)
				}
			case "link":
				if err := os.Symlink(filepath.Join(root, "missing"), marker); err != nil {
					t.Fatal(err)
				}
			case "directory":
				if err := os.Mkdir(marker, 0700); err != nil {
					t.Fatal(err)
				}
			}
			got, err := wifiModemIsolation(marker, storage)
			if got != tc.enabled || (err != nil) != tc.bad {
				t.Fatalf("enabled=%v error=%v", got, err)
			}
		})
	}
}
