// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package main

import (
	"os"
	"path/filepath"
	"testing"
)

func TestPrivatePreferences(t *testing.T) {
	root := t.TempDir()
	settings := filepath.Join(root, ".diamond-settings")
	for range 2 {
		if err := preparePreferences(root); err != nil {
			t.Fatal(err)
		}
		if info, err := os.Stat(settings); err != nil || info.Mode().Perm() != 0700 {
			t.Fatal("unsafe directory permissions")
		}
	}
	if err := os.Chmod(settings, 0755); err != nil {
		t.Fatal(err)
	}
	if preparePreferences(root) == nil {
		t.Fatal("accepted shared storage")
	}
	if err := os.Remove(settings); err != nil {
		t.Fatal(err)
	}
	if err := os.Symlink(t.TempDir(), settings); err != nil {
		t.Fatal(err)
	}
	if preparePreferences(root) == nil {
		t.Fatal("followed a redirected directory")
	}
}
