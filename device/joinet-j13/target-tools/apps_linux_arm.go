// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
//go:build linux && arm

package main

import (
	"encoding/binary"
	"errors"
	"fmt"
	"io"
	"io/fs"
	"os"
	"path/filepath"
	"syscall"
	"unsafe"
)

const (
	actdMount       = "/mnt/actd"
	appsMount       = "/mnt/apps"
	readOnlyFlags   = syscall.MS_RDONLY | syscall.MS_NODEV | syscall.MS_NOSUID
	loopSetFD       = 0x4c00
	loopClearFD     = 0x4c01
	loopGetStatus64 = 0x4c05
	loopReadOnly    = 1
)

func blockDevice(name string, major, minor uint64) (string, error) {
	for _, dir := range []string{"/dev", "/dev/block"} {
		path := filepath.Join(dir, name)
		info, err := os.Lstat(path)
		if errors.Is(err, fs.ErrNotExist) {
			continue
		}
		if err != nil {
			return "", err
		}
		if info.Mode()&os.ModeType != os.ModeDevice || info.Sys().(*syscall.Stat_t).Rdev != major<<8|minor {
			return "", fmt.Errorf("unexpected J13 block device at %s", path)
		}
		return path, nil
	}
	return "", fmt.Errorf("missing block device %s", name)
}

// A loop opened read-only with an O_RDONLY backing file must have
// LO_FLAGS_READ_ONLY in struct loop_info64 before ext4 sees the image.
func checkLoop(loop *os.File) error {
	var info [232]byte
	_, _, errno := syscall.Syscall(syscall.SYS_IOCTL, loop.Fd(), loopGetStatus64, uintptr(unsafe.Pointer(&info)))
	if errno != 0 {
		return errno
	}
	if binary.LittleEndian.Uint32(info[52:56])&loopReadOnly == 0 {
		return errors.New("kernel did not make the apps loop device read-only")
	}
	return nil
}

func verifyMount(path string, extra int32) error {
	var info syscall.Statfs_t
	if err := syscall.Statfs(path, &info); err != nil {
		return err
	}
	want := int32(readOnlyFlags) | extra
	if info.Type != 0xef53 || info.Flags&want != want {
		return fmt.Errorf("unexpected filesystem or mount flags at %s", path)
	}
	return nil
}

func prepareAppsRAM() error {
	// These are the home directories and UID assignments expected by the
	// Pixi application supervisor. All paths are under the /run tmpfs.
	for _, item := range []struct {
		path string
		uid  int
		mode os.FileMode
	}{
		{"diamond-data/native", 1000, 0700},
		{"diamond-data/apps", 65534, 0700},
		{"diamond-data/media", 65534, 0755},
		{"diamond-data/system", 0, 0700},
		{"diamond-services", 0, 0755},
	} {
		dir := filepath.Join("/run", item.path)
		if err := os.MkdirAll(dir, 0700); err != nil {
			return err
		}
		if err := os.Chown(dir, item.uid, item.uid); err != nil {
			return err
		}
		if err := os.Chmod(dir, item.mode); err != nil {
			return err
		}
	}
	// The supervisor binds this file into every chroot. There is no
	// DNS server until an actual network service configures one.
	file, err := os.OpenFile("/run/diamond-services/resolv.conf", os.O_WRONLY|os.O_CREATE|syscall.O_NOFOLLOW, 0644)
	if err != nil {
		return err
	}
	defer file.Close()
	return file.Chmod(0644)
}

// Preview files are supplied only by an explicit development boot build.
// Bind onto the RAM namespace after validating the original read-only image.
func bindLauncherPreview(id string, out io.Writer, mounts *launcherMounts) error {
	const base = "/run/diamond-launchers/"
	release, err := os.ReadFile(base + "release")
	if errors.Is(err, fs.ErrNotExist) {
		return nil
	}
	if err != nil {
		return err
	}
	if string(release) != id+"\n" {
		fmt.Fprintln(out, "Skipping launcher preview for a different apps release")
		_ = publishRadio("/run/diamond-launcher-status", "installed (preview version mismatch)\n")
		return nil
	}
	items := [][2]string{
		{"apk_starter", appsRuntime + "/opt/diamond-apk/share/apk-starter/apk_starter"},
		{"diamond-box86", appsRuntime + "/opt/diamond-apk/bin/diamond-box86"},
	}
	if _, err := os.Stat(base + "diamond-virtua"); err == nil {
		items = append(items, [2]string{"diamond-virtua", appsRuntime + "/opt/diamond-apk/bin/diamond-virtua"})
	}
	if _, err := os.Stat(base + "scripts-only"); errors.Is(err, fs.ErrNotExist) {
		items = append(items, [2]string{"diamond-windows", appsRuntime + "/usr/bin/diamond-windows"},
			[2]string{"supervisor", appsSupervisor})
		if _, err := os.Stat(base + "diamond-app-input"); err == nil {
			items = append(items, [2]string{"diamond-app-input", appsRuntime + "/usr/bin/diamond-app-input"})
		} else if !errors.Is(err, fs.ErrNotExist) {
			return err
		}
	} else if err != nil {
		return err
	}
	for i, item := range items {
		dir := item[0] == "apk_starter"
		if _, err := plainEntry(appsMount, item[1], dir); err != nil {
			return err
		}
		info, err := plainEntry(base, item[0], dir)
		if err != nil {
			return err
		}
		if info.Mode().Perm()&0005 != 0005 {
			return fmt.Errorf("launcher %s is inaccessible to apps", item[0])
		}
		items[i] = [2]string{base + item[0], "/" + item[1]}
	}
	if err := mounts.apply(items); err != nil {
		return err
	}
	_ = publishRadio("/run/diamond-launcher-status", "RAM preview\n")
	fmt.Fprintln(out, "Testing the boot image launchers in RAM")
	return nil
}

func previewMounts() *launcherMounts {
	return &launcherMounts{
		bind: func(source, target string) error {
			return syscall.Mount(source, target, "", syscall.MS_BIND, "")
		},
		readOnly: func(target string) error {
			return syscall.Mount("", target, "", syscall.MS_BIND|syscall.MS_REMOUNT|readOnlyFlags, "")
		},
		detach: func(target string) error { return syscall.Unmount(target, 0) },
	}
}

func mountApps(root fs.FS, out io.Writer) (result error) {
	if os.Geteuid() != 0 || !inJ13Initramfs(root) {
		return errors.New("apps can only be mounted by the J13 initramfs")
	}
	stage := "device check"
	defer func() {
		// Only report a known step and errno to USB Debug. Keep the full
		// error, which can include paths, in the local boot log.
		if result != nil && !errors.Is(result, errAppsMissing) {
			var code syscall.Errno
			if errors.As(result, &code) {
				stage += fmt.Sprintf(" (errno %d)", code)
			}
			_ = publishRadio("/run/diamond-apps-failure", stage+"\n")
		}
	}()
	pin, err := appsMediaPin(root)
	if err != nil {
		return err
	}
	source, err := blockDevice("actd", 93, 24)
	if err != nil {
		return err
	}
	loopPath, err := blockDevice("loop0", 7, 0)
	if err != nil {
		return err
	}
	stage = "internal storage mount"
	if attribute(root, "run/diamond-j13-vault-storage") == "actd" {
		if err := syscall.Mount(privateData, actdMount, "", syscall.MS_BIND, ""); err != nil {
			return err
		}
		if err := syscall.Mount("", actdMount, "", syscall.MS_BIND|syscall.MS_REMOUNT|readOnlyFlags|syscall.MS_NOEXEC, ""); err != nil {
			syscall.Unmount(actdMount, 0)
			return err
		}
	} else if err := syscall.Mount(source, actdMount, "ext4", readOnlyFlags|syscall.MS_NOEXEC, "noload"); err != nil {
		return fmt.Errorf("mount read-only userdata: %w", err)
	}
	// Neither mount is exposed under /run, which is shared into app
	// namespaces. All staging paths stay below the root-only /mnt.
	defer func() {
		if result != nil {
			syscall.Unmount(actdMount, 0)
		}
	}()
	if err := verifyMount(actdMount, syscall.MS_NOEXEC); err != nil {
		return err
	}
	fmt.Fprintln(out, "Attaching J13 apps image read-only")
	stage = "apps image check"
	image, err := openAppsImage(actdMount, pin)
	if err != nil {
		return err
	}
	defer image.Close()
	stage = "loop attachment"
	loop, err := os.OpenFile(loopPath, os.O_RDONLY|syscall.O_NOFOLLOW, 0)
	if err != nil {
		return err
	}
	defer loop.Close()
	if err := control(loop, loopSetFD, image.Fd()); err != nil {
		return fmt.Errorf("attach loop0: %w", err)
	}
	defer func() {
		if result != nil {
			control(loop, loopClearFD, 0)
		}
	}()
	if err := checkLoop(loop); err != nil {
		return err
	}
	stage = "apps filesystem mount"
	if err := syscall.Mount(loopPath, appsMount, "ext4", readOnlyFlags, "noload"); err != nil {
		return fmt.Errorf("mount verified J13 apps: %w", err)
	}
	defer func() {
		if result != nil {
			syscall.Unmount(appsMount, 0)
		}
	}()
	if err := verifyMount(appsMount, 0); err != nil {
		return err
	}
	stage = "release check"
	id, err := appsRelease(appsMount)
	if err != nil {
		return err
	}
	stage = "session setup"
	if err := prepareAppsRAM(); err != nil {
		return err
	}
	stage = "runtime mount"
	for _, relative := range []string{appsRuntime, appsSupervisor} {
		target := "/" + relative
		if err := syscall.Mount(filepath.Join(appsMount, relative), target, "", syscall.MS_BIND, ""); err != nil {
			return err
		}
		defer func(path string) {
			if result != nil {
				syscall.Unmount(path, 0)
			}
		}(target)
		if err := syscall.Mount("", target, "", syscall.MS_BIND|syscall.MS_REMOUNT|readOnlyFlags, ""); err != nil {
			return err
		}
		if err := verifyMount(target, 0); err != nil {
			return err
		}
	}
	stage = "launcher mount"
	preview := previewMounts()
	if err := bindLauncherPreview(id, out, preview); err != nil {
		if undo := preview.undo(); undo != nil {
			return fmt.Errorf("J13 launcher preview rollback: %w", errors.Join(err, undo))
		}
		fmt.Fprintln(out, "Using installed launchers:", err)
		_ = publishRadio("/run/diamond-launcher-status", "installed (RAM preview failed)\n")
	}
	defer func() {
		if result != nil {
			_ = preview.undo()
		}
	}()
	stage = "ready marker"
	if cleanup, audioErr := bindAppAudio("/" + appsRuntime); audioErr != nil {
		// A missing optional mixer must not prevent the dashboard, Vault
		// or applications that do not play sound from starting.
		fmt.Fprintln(out, "J13 app audio unavailable:", audioErr)
	} else {
		defer func() {
			if result != nil {
				cleanup()
			}
		}()
		fmt.Fprintln(out, "J13 ALSA playback routed to actsnd")
	}
	var header [17]byte
	if _, err := image.ReadAt(header[:], 0); err == nil && string(header[:8]) == "DMAPP003" {
		_ = os.WriteFile("/run/diamond-apps-version", []byte(fmt.Sprintln(binary.LittleEndian.Uint64(header[9:]))), 0600)
		_ = os.WriteFile("/run/diamond-apps-device", []byte(loopPath+"\n"), 0600)
	}
	if _, err := os.Stat("/opt/diamond/bin/diamond-debug-transfer"); err == nil {
		if err := mountDebugStore(); err != nil {
			fmt.Fprintln(out, "USB deployment unavailable:", err)
		}
	}
	if err := os.WriteFile("/run/diamond-apps-ready", []byte(id+"\n"), 0600); err != nil {
		return err
	}
	fmt.Fprintf(out, "J13 apps release %s available with RAM-only session storage\n", id)
	return nil
}
