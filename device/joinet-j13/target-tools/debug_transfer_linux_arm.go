// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
//go:build linux && arm

package main

import (
	"errors"
	"os"
	"syscall"
)

// Expose only a dedicated directory from the verified private ext4 volume
// at the path shared by the tablet supervisor and the transfer service.
func mountDebugStore() error {
	const store = privateData + "/.diamond-deploy"
	const target = "/run/diamond-data/system/usb-debug"
	const ipc = "/run/diamond-usb-debug"
	if field("/run/diamond-j13-vault-storage") != "actd" || !privateDir("/run/diamond-data/system") {
		return os.ErrPermission
	}
	var fs syscall.Statfs_t
	if err := syscall.Statfs(privateData, &fs); err != nil || fs.Type != 0xef53 || fs.Flags&syscall.MS_RDONLY != 0 {
		return os.ErrPermission
	}
	for _, d := range []struct {
		path string
		mode os.FileMode
	}{
		{ipc, 0700}, {store, 0700}, {store + "/apps", 0755}, {store + "/files", 0700}, {target, 0700},
	} {
		if err := os.Mkdir(d.path, d.mode); err == nil {
			if err = os.Chmod(d.path, d.mode); err != nil {
				return err
			}
		} else if !errors.Is(err, os.ErrExist) {
			return err
		}
		st, err := os.Lstat(d.path)
		if err != nil || !st.IsDir() || st.Mode().Perm() != d.mode || st.Sys().(*syscall.Stat_t).Uid != 0 {
			return os.ErrPermission
		}
	}
	if err := syscall.Mount(store, target, "", syscall.MS_BIND, ""); err != nil {
		return err
	}
	if err := publishRadio(ipc+"/persistent", "enabled\n"); err != nil {
		syscall.Unmount(target, 0)
		return err
	}
	return nil
}
