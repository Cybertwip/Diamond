//go:build !windows

// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package main

import (
	"errors"
	"os"
	"path/filepath"
)

func publishSplashBackupFile(final, durableStop string) error {
	if err := os.Rename(final+".partial", final); err != nil {
		return err
	}
	// Persist the new name and every newly created directory entry.
	for current := filepath.Dir(final); ; current = filepath.Dir(current) {
		parent, err := os.Open(current)
		if err != nil {
			return err
		}
		err = parent.Sync()
		_ = parent.Close()
		if err != nil || current == durableStop {
			return err
		}
		if filepath.Dir(current) == current {
			return errors.New("backup ancestor changed during sync")
		}
	}
}
