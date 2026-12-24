// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package main

import "golang.org/x/sys/windows"

// FlushFileBuffers requires write access and fails on a directory opened
// with os.Open. Publish each synced file with a same-directory write-through
// move. Omitting MOVEFILE_REPLACE_EXISTING protects any existing backup.
func publishSplashBackupFile(final, _ string) error {
	from, err := windows.UTF16PtrFromString(final + ".partial")
	if err != nil {
		return err
	}
	to, err := windows.UTF16PtrFromString(final)
	if err != nil {
		return err
	}
	return windows.MoveFileEx(from, to, windows.MOVEFILE_WRITE_THROUGH)
}
