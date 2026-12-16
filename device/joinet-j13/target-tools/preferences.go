// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package main

import (
	"errors"
	"os"
	"path/filepath"
)

// Existing Android userdata can contain files we did not create. Never
// follow a link or take ownership of another application's directory.
func preparePreferences(root string) error {
	dir := filepath.Join(root, ".diamond-settings")
	if err := os.Mkdir(dir, 0700); err != nil && !os.IsExist(err) {
		return err
	}
	if !privateDir(dir) {
		return errors.New("unsafe J13 settings directory")
	}
	return nil
}
