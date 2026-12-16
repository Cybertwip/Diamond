// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package main

import (
	"encoding/hex"
	"errors"
	"os"
	"path/filepath"
	"syscall"
)

// Same record format as the handheld and Pixi. Only public keys and a
// display name are stored. A computer must still prove its key on every link.
type debugHosts struct {
	store, temporary string
}

func boardHosts() debugHosts {
	const temp = "/run/diamond-usb-debug/paired-hosts"
	if field("/run/diamond-preferences-ready") == "actd" {
		return debugHosts{privateData + "/.diamond-settings/paired-hosts", temp}
	}
	return debugHosts{temp, temp}
}

func privateDir(path string) bool {
	st, err := os.Lstat(path)
	return err == nil && st.IsDir() && st.Mode().Perm() == 0700 && st.Sys().(*syscall.Stat_t).Uid == uint32(os.Geteuid())
}

func openHosts(path string) (*os.File, error) {
	parent := filepath.Dir(path)
	if !privateDir(parent) {
		return nil, os.ErrPermission
	}
	if err := os.Mkdir(path, 0700); err == nil {
		f, err := os.Open(parent)
		if err != nil {
			return nil, err
		}
		defer f.Close()
		if err = f.Sync(); err != nil {
			return nil, err
		}
	} else if !os.IsExist(err) {
		return nil, err
	}
	if !privateDir(path) {
		return nil, os.ErrPermission
	}
	return os.OpenFile(path, os.O_RDONLY|syscall.O_DIRECTORY|syscall.O_NOFOLLOW, 0)
}

func (h debugHosts) record(key string) string {
	return filepath.Join(h.store, hex.EncodeToString([]byte(key)))
}

func (h debugHosts) known(key string) bool {
	if len(key) != 32 || !privateDir(filepath.Dir(h.store)) || !privateDir(h.store) {
		return false
	}
	st, err := os.Lstat(h.record(key))
	if err != nil || !st.Mode().IsRegular() || st.Mode().Perm() != 0600 || st.Size() < 1 || st.Size() > 63 {
		return false
	}
	sys := st.Sys().(*syscall.Stat_t)
	return sys.Uid == uint32(os.Geteuid()) && sys.Nlink == 1
}

// The dashboard locks and removes the temporary directory on revoke-all.
// Pin it before showing the prompt, so a delayed "allow" cannot undo a revoke.
func (h debugHosts) approve(guard *os.File, key, name string) error {
	if err := syscall.Flock(int(guard.Fd()), syscall.LOCK_EX); err != nil {
		return err
	}
	defer syscall.Flock(int(guard.Fd()), syscall.LOCK_UN)
	original, e1 := guard.Stat()
	live, e2 := os.Lstat(h.temporary)
	if e1 != nil || e2 != nil || !os.SameFile(original, live) {
		return errors.New("pairing revoked")
	}
	dir, err := openHosts(h.store)
	if err != nil {
		return err
	}
	defer dir.Close()
	if h.known(key) {
		return nil
	}
	path := h.record(key)
	f, err := os.OpenFile(path, os.O_CREATE|os.O_EXCL|os.O_WRONLY|syscall.O_NOFOLLOW, 0600)
	if err != nil {
		return err
	}
	_, err = f.WriteString(name)
	if err == nil {
		err = f.Sync()
	}
	if e := f.Close(); err == nil {
		err = e
	}
	if err == nil {
		err = dir.Sync()
	}
	if err != nil {
		os.Remove(path)
		dir.Sync()
	}
	return err
}

func (h debugHosts) forget(key string) error {
	if !h.known(key) {
		return os.ErrPermission
	}
	dir, err := os.Open(h.store)
	if err != nil {
		return err
	}
	defer dir.Close()
	if err = os.Remove(h.record(key)); err != nil {
		return err
	}
	return dir.Sync()
}
