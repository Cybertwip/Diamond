// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package main

import (
	"fmt"
	"os"
	"path/filepath"
	"sort"
	"strings"
	"syscall"
	"time"
)

const sdRoot = "/storage/SD"
const sdReady = "/run/diamond-sd-ready"
const usbVolumes = "/run/diamond-usb-volumes"
const pcLUN = "/sys/kernel/config/usb_gadget/diamond-pc/functions/mass_storage.share/lun.0/file"
const pcRequest = "/run/diamond-sd-export"
const pcReady = "/run/diamond-sd-export-ready"

func volumeStatus(path, value string) error {
	tmp := path + ".new"
	if err := os.WriteFile(tmp, []byte(value+"\n"), 0600); err != nil {
		return err
	}
	return os.Rename(tmp, path)
}

// Never accept a stale device node or a path supplied in a UI request.
func volumeDevice(name string) (string, error) {
	dev := "/dev/" + name
	var st syscall.Stat_t
	if err := syscall.Lstat(dev, &st); err != nil {
		return "", err
	}
	n := uint64(st.Rdev)
	id := fmt.Sprintf("%d:%d", (n>>8)&0xfff, (n&255)|((n>>12)&0xfff00))
	expected, err := os.ReadFile("/sys/class/block/" + name + "/dev")
	if st.Mode&syscall.S_IFMT != syscall.S_IFBLK || err != nil || strings.TrimSpace(string(expected)) != id {
		return "", syscall.ENODEV
	}
	return dev, nil
}

func mountVolume(name, root string, card bool) (string, error) {
	dev, err := volumeDevice(name)
	if err != nil {
		return "", err
	}
	for _, fs := range []string{"vfat", "exfat", "ext4"} {
		flags := uintptr(syscall.MS_NODEV | syscall.MS_NOSUID | syscall.MS_NOEXEC)
		opts := ""
		if !card || fs != "ext4" {
			flags |= syscall.MS_RDONLY
		}
		if fs != "ext4" {
			opts = "dmask=0022,fmask=0133"
		} else if !card {
			opts = "noload"
		}
		if err := syscall.Mount(dev, root, fs, flags, opts); err == nil {
			return fs, nil
		}
	}
	return "", syscall.ENODEV
}

// Require a USB ancestor in sysfs. A SCSI disk name alone also matches
// internal disks, including UFS. Only mount leaf volumes, read-only.
func usbDisks(block string) map[string]string {
	result := map[string]string{}
	entries, _ := os.ReadDir(block)
	for _, entry := range entries {
		name := entry.Name()
		if !strings.HasPrefix(name, "sd") || len(name) < 3 || strings.Trim(name[2:], "abcdefghijklmnopqrstuvwxyz") != "" {
			continue
		}
		disk := filepath.Join(block, name)
		device, err := filepath.EvalSymlinks(filepath.Join(disk, "device"))
		if err != nil {
			continue
		}
		usb := false
		for p := device; filepath.Dir(p) != p; p = filepath.Dir(p) {
			link, _ := os.Readlink(filepath.Join(p, "subsystem"))
			if filepath.Base(link) == "usb" {
				usb = true
				break
			}
		}
		if !usb {
			continue
		}
		data, err := os.ReadFile(filepath.Join(disk, "diskseq"))
		seq := strings.TrimSpace(string(data))
		if err != nil || seq == "" || strings.Trim(seq, "0123456789") != "" {
			continue
		}
		children, err := os.ReadDir(disk)
		if err != nil {
			continue
		}
		partitioned := false
		for _, child := range children {
			part := child.Name()
			suffix, ok := strings.CutPrefix(part, name)
			if !ok || suffix == "" || strings.Trim(suffix, "0123456789") != "" {
				continue
			}
			partitioned = true
			if _, err := os.Stat(filepath.Join(disk, part, "partition")); err == nil {
				result[part] = seq
			}
		}
		if !partitioned {
			result[name] = seq
		}
	}
	return result
}

type usbMounts map[string]string

func (active usbMounts) update(found map[string]string) {
	changed := false
	for name, seq := range active {
		if found[name] == seq {
			continue
		}
		root := "/storage/usb-" + name
		if syscall.Unmount(root, syscall.MNT_DETACH) != nil {
			continue
		}
		os.Remove(root)
		delete(active, name)
		changed = true
	}
	for name, seq := range found {
		if active[name] != "" {
			continue
		}
		root := "/storage/usb-" + name
		if os.Mkdir(root, 0700) != nil {
			continue
		}
		if _, err := mountVolume(name, root, false); err != nil {
			os.Remove(root)
			continue
		}
		active[name] = seq
		changed = true
	}
	if changed {
		var list []string
		for name, seq := range active {
			list = append(list, name+" "+seq)
		}
		sort.Strings(list)
		if len(list) == 0 {
			os.Remove(usbVolumes)
		} else {
			volumeStatus(usbVolumes, strings.Join(list, "\n"))
		}
	}
}

func (m *serviceManager) watchCard() {
	if err := os.Mkdir(sdRoot, 0700); err != nil {
		m.state("sd-card", err.Error())
		return
	}
	defer os.Remove(sdRoot)
	os.Remove(sdReady)
	os.Remove(pcReady)
	os.Remove(usbVolumes)
	disks := usbMounts{}
	defer disks.update(nil)
	lock, err := os.OpenFile("/run/diamond-sd.lock", os.O_CREATE|os.O_RDWR, 0600)
	if err != nil {
		m.state("sd-card", err.Error())
		return
	}
	defer lock.Close()
	var previous, mounted, exported string
	drop := func(flags int) bool {
		if mounted == "" {
			return true
		}
		if err := syscall.Unmount(sdRoot, flags); err != nil {
			m.state("sd-card", err.Error())
			return false
		}
		os.Remove(sdReady)
		mounted = ""
		previous = ""
		return true
	}
	defer drop(syscall.MNT_DETACH)
	// While a LUN exists, exclude app namespaces and never mount the card
	// locally. Only a normal, non-lazy unmount may precede a writable export.
	export := func(key string) error {
		if mounted == "" || previous != key {
			return syscall.ENODEV
		}
		name := mounted
		dev, err := volumeDevice(name)
		if err != nil {
			return err
		}
		// The dashboard polls the export request every 500 ms. Give an
		// in-progress media scan time to release its directory handle.
		for attempt := 0; !drop(0); attempt++ {
			if attempt >= 4 {
				return syscall.EBUSY
			}
			time.Sleep(150 * time.Millisecond)
			if _, err := os.Stat(pcRequest); err != nil {
				return err
			}
		}
		// A bind retained by a different namespace also holds the filesystem.
		fd, err := syscall.Open(dev, syscall.O_EXCL|syscall.O_RDWR|syscall.O_CLOEXEC|syscall.O_NOFOLLOW, 0)
		if err != nil {
			return err
		}
		syscall.Close(fd)
		seq, volumes := sdVolumes("/sys/class/block")
		if key != seq+":"+strings.Join(volumes, ",") {
			return syscall.ENODEV
		}
		return os.WriteFile(pcLUN, []byte(dev+"\n"), 0600)
	}
	ticker := time.NewTicker(500 * time.Millisecond)
	defer ticker.Stop()
	var nextUSB time.Time
	for {
		if time.Now().After(nextUSB) {
			disks.update(usbDisks("/sys/class/block"))
			nextUSB = time.Now().Add(2 * time.Second)
		}
		seq, volumes := sdVolumes("/sys/class/block")
		key := seq + ":" + strings.Join(volumes, ",")
		request, _ := os.ReadFile(pcRequest)
		_, lunErr := os.Stat(pcLUN)
		if exported != "" {
			if os.IsNotExist(lunErr) {
				os.Remove(pcReady)
				syscall.Flock(int(lock.Fd()), syscall.LOCK_UN)
				exported = ""
			} else if key != exported {
				os.Remove(pcReady)
			}
		} else if lunErr == nil && len(request) > 0 {
			if syscall.Flock(int(lock.Fd()), syscall.LOCK_EX|syscall.LOCK_NB) == nil {
				exported = key
				if err := export(key); err != nil {
					m.state("sd-card", err.Error())
					volumeStatus(pcReady, "busy")
				} else {
					m.state("sd-card", "PC mode")
					volumeStatus(pcReady, strings.TrimSpace(string(request)))
				}
			}
		} else if os.IsNotExist(lunErr) && key != previous && drop(syscall.MNT_DETACH) {
			previous = key
			status := "absent"
			for _, name := range volumes {
				fs, err := mountVolume(name, sdRoot, true)
				if os.IsNotExist(err) {
					previous = ""
					status = "waiting for device node"
					break
				}
				if err != nil {
					status = "no supported filesystem on SD card"
					continue
				}
				mounted = name
				status = name + " " + fs
				if err = volumeStatus(sdReady, status+" "+seq); err != nil {
					drop(0)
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
