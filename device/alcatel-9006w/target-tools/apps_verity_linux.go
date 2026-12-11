// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
//go:build linux

package main

import (
	"encoding/binary"
	"fmt"
	"io"
	"os"
	"path/filepath"
	"runtime"
	"strconv"
	"strings"
	"syscall"
	"time"
	"unsafe"
)

func appsDMCall(control *os.File, cmd uint32, b []byte) error {
	// _IOWR(0xfd, cmd, struct dm_ioctl) from Linux ARM UAPI.
	_, _, errno := syscall.Syscall(syscall.SYS_IOCTL, control.Fd(), uintptr(0xc138fd00|cmd), uintptr(unsafe.Pointer(&b[0])))
	runtime.KeepAlive(b)
	if errno != 0 {
		return fmt.Errorf("device mapper command %d: %w", cmd, errno)
	}
	if binary.LittleEndian.Uint32(b[:4]) != 4 {
		return fmt.Errorf("unsupported device mapper ABI")
	}
	return nil
}

func appsDMOpen() (*os.File, error) {
	if runtime.GOARCH != "arm" || os.Getuid() != 0 || os.Geteuid() != 0 {
		return nil, fmt.Errorf("apps verity requires root on the ARM32 tablet")
	}
	f, err := os.OpenFile("/dev/mapper/control", os.O_RDWR|syscall.O_NOFOLLOW, 0)
	if err != nil {
		return nil, err
	}
	info, err := f.Stat()
	if err != nil || info.Mode()&os.ModeCharDevice == 0 {
		f.Close()
		return nil, fmt.Errorf("device mapper control is not a character device")
	}
	return f, nil
}

func appsDevNumbers(dev uint64) (uint64, uint64) {
	return ((dev >> 8) & 0xfff) | ((dev >> 32) & 0xfffff000), (dev & 0xff) | ((dev >> 12) & 0xffffff00)
}

func appsBlockNumbers(path string) (uint64, error) {
	info, err := os.Lstat(path)
	if err != nil {
		return 0, err
	}
	st, ok := info.Sys().(*syscall.Stat_t)
	if !ok || info.Mode()&os.ModeDevice == 0 || info.Mode()&os.ModeCharDevice != 0 {
		return 0, fmt.Errorf("not a direct block node: %s", path)
	}
	return uint64(st.Rdev), nil
}

func openAppsVerity(device, blocks, root, salt, sectors string, output io.Writer) (result error) {
	if !appsRawPartition.MatchString(device) || !appsHex(root) || !appsHex(salt) {
		return fmt.Errorf("invalid apps verity inputs")
	}
	n, capacity, err := appsVerityGeometry(blocks, sectors)
	if err != nil {
		return err
	}
	raw, err := appsBlockNumbers(device)
	if err != nil {
		return err
	}
	major, minor := appsDevNumbers(raw)
	token := fmt.Sprintf("%d:%d", major, minor)
	sys := "/sys/class/block/" + filepath.Base(device)
	rawSize, err := os.ReadFile(sys + "/size")
	if err != nil || strings.TrimSpace(string(rawSize)) != strconv.FormatUint(capacity, 10) {
		return fmt.Errorf("apps verity partition size differs from pinned size")
	}
	rawDev, err := os.ReadFile(sys + "/dev")
	if err != nil || strings.TrimSpace(string(rawDev)) != token {
		return fmt.Errorf("apps verity device number mismatch")
	}
	table, err := appsDMTable(token, n, root, salt)
	if err != nil {
		return err
	}
	control, err := appsDMOpen()
	if err != nil {
		return err
	}
	defer control.Close()
	create := appsDMBuffer(appsDMHeader, root, appsDMCreate, 0)
	// A collision is an error. Never reuse or remove an existing mapping.
	if err = appsDMCall(control, appsDMCreate, create); err != nil {
		return err
	}
	defer func() {
		if result != nil {
			if cleanup := appsDMCall(control, appsDMRemove, appsDMBuffer(appsDMHeader, root, appsDMRemove, 0)); cleanup != nil {
				result = fmt.Errorf("%v; verity cleanup: %w", result, cleanup)
			}
		}
	}()
	if err = appsDMCall(control, appsDMTableLoad, table); err != nil {
		return err
	}
	if err = appsDMCall(control, appsDMResume, appsDMBuffer(appsDMHeader, root, appsDMResume, 0)); err != nil {
		return err
	}
	status := appsDMBuffer(appsDMHeader, root, appsDMStatus, 0)
	if err = appsDMCall(control, appsDMStatus, status); err != nil {
		return err
	}
	flags := binary.LittleEndian.Uint32(status[28:32])
	if flags&(appsDMReadOnly|appsDMActive|appsDMSuspended) != appsDMReadOnly|appsDMActive ||
		binary.LittleEndian.Uint32(status[20:24]) != 1 {
		return fmt.Errorf("apps verity mapping is not active, read-only, single-target")
	}
	dev := binary.LittleEndian.Uint64(status[40:48])
	major, minor = appsDevNumbers(dev)
	devlink := fmt.Sprintf("/sys/dev/block/%d:%d", major, minor)
	for i := 0; i < 40; i++ {
		real, err := filepath.EvalSymlinks(devlink)
		if err == nil && appsDMNode.MatchString(filepath.Base(real)) {
			name, e1 := os.ReadFile(real + "/dm/name")
			id, e2 := os.ReadFile(real + "/dm/uuid")
			ro, e3 := os.ReadFile(real + "/ro")
			size, e4 := os.ReadFile(real + "/size")
			path := "/dev/" + filepath.Base(real)
			node, e5 := appsBlockNumbers(path)
			if e1 == nil && e2 == nil && e3 == nil && e4 == nil && e5 == nil &&
				strings.TrimSpace(string(name)) == appsVerityName && strings.TrimSpace(string(id)) == "DIAMOND-VERITY-"+root &&
				strings.TrimSpace(string(ro)) == "1" && strings.TrimSpace(string(size)) == strconv.FormatUint(n*8, 10) && node == dev {
				_, err = fmt.Fprintln(output, path)
				return err
			}
		}
		time.Sleep(50 * time.Millisecond)
	}
	return fmt.Errorf("verified device-mapper node was not registered")
}

func closeAppsVerity(root string) error {
	if !appsHex(root) {
		return fmt.Errorf("invalid apps verity identity")
	}
	control, err := appsDMOpen()
	if err != nil {
		return err
	}
	defer control.Close()
	// Lookup by our boot-pinned UUID, not a caller-supplied mapping name.
	// Never force removal of a busy mapping.
	return appsDMCall(control, appsDMRemove, appsDMBuffer(appsDMHeader, root, appsDMRemove, 0))
}
