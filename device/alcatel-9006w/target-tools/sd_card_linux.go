// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package main

import (
	"os"
	"strings"
	"syscall"
	"time"
)

const sdRoot = "/storage/SD"
const sdReady = "/run/diamond-sd-ready"

func mountCard(name string) (string, error) {
	dev := "/dev/" + name
	var st syscall.Stat_t
	if err := syscall.Lstat(dev, &st); err != nil {
		return "", err
	}
	if st.Mode&syscall.S_IFMT != syscall.S_IFBLK {
		return "", syscall.ENODEV
	}
	flags := uintptr(syscall.MS_NODEV | syscall.MS_NOSUID | syscall.MS_NOEXEC)
	// Android and Windows bind only their own private ext4 directories.
	// FAT volumes are for browsing and playback only.
	for _, fs := range []string{"vfat", "exfat", "ext4"} {
		opts := ""
		mode := flags
		if fs != "ext4" {
			mode |= syscall.MS_RDONLY
			opts = "dmask=0022,fmask=0133"
		}
		if err := syscall.Mount(dev, sdRoot, fs, mode, opts); err == nil {
			return fs, nil
		}
	}
	return "", syscall.ENODEV
}

func (m *serviceManager) watchCard() {
	// The mountpoint must be ours. Never cover an existing mount.
	if err := os.Mkdir(sdRoot, 0700); err != nil {
		m.state("sd-card", err.Error())
		return
	}
	defer os.Remove(sdRoot)
	var previous string
	mounted := false
	drop := func() bool {
		if !mounted {
			return true
		}
		_ = os.Remove(sdReady)
		if err := syscall.Unmount(sdRoot, syscall.MNT_DETACH); err != nil {
			m.state("sd-card", err.Error())
			return false
		}
		mounted = false
		return true
	}
	defer drop()
	ticker := time.NewTicker(2 * time.Second)
	defer ticker.Stop()
	for {
		seq, volumes := sdVolumes("/sys/class/block")
		key := seq + ":" + strings.Join(volumes, ",")
		if key != previous && drop() {
			previous = key
			status := "absent"
			for _, name := range volumes {
				fs, err := mountCard(name)
				if os.IsNotExist(err) {
					previous = ""
					status = "waiting for device node"
					break
				}
				if err != nil {
					status = "no supported filesystem on SD card"
					continue
				}
				mounted = true
				status = name + " " + fs
				if err = os.WriteFile(sdReady, []byte(status+"\n"), 0600); err != nil {
					drop()
					status = err.Error()
				}
				break
			}
			m.state("sd-card", status)
		}
		select {
		case <-m.ctx.Done():
			return
		case <-ticker.C:
		}
	}
}
