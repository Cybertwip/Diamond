// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
//go:build linux && arm

package main

import (
	"errors"
	"io/fs"
	"os"
	"strconv"
	"syscall"
)

// Keep userdata behind /mnt (root only). The dashboard and Vault use
// separate private directories. App images have a read-only bind mount.
func mountVault(root fs.FS) error {
	if os.Geteuid() != 0 || !isGS702C(root) || !inJ13Initramfs(root) ||
		attribute(root, "sys/class/block/actd/dev") != "93:24" ||
		attribute(root, "sys/class/block/actd/size") != strconv.Itoa(actdSectors) {
		return errors.New("no verified J13 data partition")
	}
	source, err := blockDevice("actd", 93, 24)
	if err != nil {
		return err
	}
	const flags = syscall.MS_NODEV | syscall.MS_NOSUID | syscall.MS_NOEXEC
	if err = syscall.Mount(source, privateData, "ext4", flags, "errors=remount-ro"); err != nil {
		return err
	}
	var st syscall.Statfs_t
	if syscall.Statfs(privateData, &st) != nil || st.Type != 0xef53 || st.Flags&(flags|syscall.MS_RDONLY) != flags {
		syscall.Unmount(privateData, 0)
		return errors.New("actd was not mounted as private writable ext4")
	}
	if err = publishRadio("/run/diamond-j13-vault-storage", "actd\n"); err != nil {
		syscall.Unmount(privateData, 0)
		return err
	}
	// A broken preferences directory must not hide an existing Vault.
	if err = preparePreferences(privateData); err != nil {
		return err
	}
	return publishRadio("/run/diamond-preferences-ready", "actd\n")
}
