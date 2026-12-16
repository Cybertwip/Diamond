// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package main

import (
	"encoding/binary"
	"encoding/hex"
	"errors"
	"fmt"
	"io"
	"io/fs"
	"os"
	"path/filepath"
	"strconv"
	"strings"
	"syscall"
)

const (
	appsFilename   = "diamond/diamond-apps.img"
	appsRuntime    = "opt/diamond/runtime"
	appsSupervisor = "opt/diamond/bin/diamond-app-supervisor"
	appsAlignment  = 1 << 20
	actdSectors    = 13221888
	privateData    = "/mnt/private"
)

var errAppsMissing = errors.New("J13 apps image is not installed")

// The development launcher is optional. A failed bind or read-only remount
// must leave a complete installed release, never a mix of the two versions.
type launcherMounts struct {
	bind     func(source, target string) error
	readOnly func(target string) error
	detach   func(target string) error
	targets  []string
}

func (m *launcherMounts) apply(items [][2]string) error {
	for _, item := range items {
		if err := m.bind(item[0], item[1]); err != nil {
			return fmt.Errorf("bind %s: %w", filepath.Base(item[0]), err)
		}
		m.targets = append(m.targets, item[1])
		if err := m.readOnly(item[1]); err != nil {
			return fmt.Errorf("protect %s: %w", filepath.Base(item[0]), err)
		}
	}
	return nil
}

func (m *launcherMounts) undo() error {
	var failures error
	for i := len(m.targets) - 1; i >= 0; i-- {
		failures = errors.Join(failures, m.detach(m.targets[i]))
	}
	m.targets = nil
	return failures
}

type appsPin struct {
	size int64 // Zero on board-only builds, which require a versioned image.
}

func hexDigest(s string) bool {
	if len(s) != 64 || strings.ToLower(s) != s {
		return false
	}
	_, err := hex.DecodeString(s)
	return err == nil
}

func parseAppsPin(data string) (appsPin, error) {
	lines := strings.Split(data, "\n")
	if len(lines) != 3 || !hexDigest(lines[0]) || lines[2] != "" {
		return appsPin{}, errors.New("invalid J13 apps pin")
	}
	size, err := strconv.ParseInt(lines[1], 10, 64)
	if err != nil || size < appsAlignment || size >= actdSectors*512 || size%appsAlignment != 0 || lines[1] != strconv.FormatInt(size, 10) {
		return appsPin{}, errors.New("invalid J13 apps size")
	}
	// The digest binds the package at flash time. Untagged images retain
	// the original extent until the first authenticated CTW update.
	return appsPin{size: size}, nil
}

// Only inspect known paths on the two read-only mounts. A symlink in
// the Diamond directory must not redirect discovery outside userdata.
func plainEntry(root, relative string, directory bool) (os.FileInfo, error) {
	if !fs.ValidPath(relative) || relative == "." {
		return nil, errors.New("invalid J13 apps path")
	}
	parts := strings.Split(relative, "/")
	var entry os.FileInfo
	for i, part := range parts {
		root = filepath.Join(root, part)
		info, err := os.Lstat(root)
		if err != nil {
			return nil, err
		}
		wantDir := directory || i != len(parts)-1
		if (wantDir && !info.IsDir()) || (!wantDir && !info.Mode().IsRegular()) {
			return nil, fmt.Errorf("unexpected file type at %s", root)
		}
		entry = info
	}
	return entry, nil
}

// Keep the read-only file open until LOOP_SET_FD. The loop device is given
// this same descriptor, never a second lookup of a filename from Android.
func openAppsImage(root string, pin appsPin) (*os.File, error) {
	info, err := plainEntry(root, appsFilename, false)
	if errors.Is(err, fs.ErrNotExist) {
		return nil, errAppsMissing
	}
	if err != nil {
		return nil, err
	}
	// Match the private installation layout used by stock recovery and CTW.
	// Android userdata can also contain unrelated, user-writable files.
	dir, err := os.Lstat(filepath.Join(root, filepath.Dir(appsFilename)))
	if err != nil {
		return nil, err
	}
	owner := uint32(os.Geteuid())
	parent := dir.Sys().(*syscall.Stat_t)
	st := info.Sys().(*syscall.Stat_t)
	if dir.Mode() != os.ModeDir|0700 || parent.Uid != owner || info.Mode() != 0600 ||
		st.Uid != owner || st.Dev != parent.Dev || st.Nlink != 1 {
		return nil, errors.New("expected a private J13 apps installation")
	}
	f, err := os.OpenFile(filepath.Join(root, appsFilename), os.O_RDONLY|syscall.O_NOFOLLOW, 0)
	if err != nil {
		return nil, err
	}
	opened, err := f.Stat()
	if err != nil || !os.SameFile(info, opened) {
		f.Close()
		return nil, errors.New("J13 apps image changed while opening")
	}
	if err := checkAppsExtent(f, opened.Size(), pin); err != nil {
		f.Close()
		return nil, err
	}
	return f, nil
}

// Signatures and increasing versions are checked at installation time. Read
// only the reserved boot area and superblock here, leaving the loop fd at zero.
func checkAppsExtent(f *os.File, size int64, pin appsPin) error {
	var pending [8]byte
	if _, err := f.ReadAt(pending[:], 512); err != nil {
		return err
	}
	if string(pending[:]) == "DMPEND03" {
		return errors.New("incomplete J13 apps update")
	}
	var tag [17]byte
	if _, err := f.ReadAt(tag[:], 0); err != nil {
		return err
	}
	if string(tag[:8]) != "DMAPP003" {
		if pin.size == 0 || string(tag[:5]) == "DMAPP" || size != pin.size {
			return errors.New("invalid legacy J13 apps image size or tag")
		}
		return nil
	}
	if tag[8] != 32 || binary.LittleEndian.Uint64(tag[9:]) == 0 ||
		size < appsAlignment || size > 2<<30 || size%appsAlignment != 0 {
		return errors.New("invalid J13 ARM32 apps update")
	}
	var sb [136]byte
	if _, err := f.ReadAt(sb[:], 1024); err != nil {
		return err
	}
	le := binary.LittleEndian
	blocks := int64(le.Uint32(sb[4:]))
	if le.Uint16(sb[56:]) != 0xef53 || le.Uint32(sb[24:]) != 2 || le.Uint32(sb[96:])&^0x42 != 0 ||
		string(sb[120:]) != "DIAMOND_APPS\x00\x00\x00\x00" || blocks < 2 {
		return errors.New("unexpected J13 apps filesystem")
	}
	// The shared 4 KiB SHA-256 tree has 128 child hashes per block.
	total := blocks
	for blocks > 1 {
		blocks = (blocks + 127) / 128
		total += blocks
	}
	if (total*4096+appsAlignment-1)/appsAlignment*appsAlignment != size {
		return errors.New("J13 apps update has the wrong extent")
	}
	return nil
}

func appsRelease(root string) (string, error) {
	readMarker := func(name string, expected int64) (string, error) {
		info, err := plainEntry(root, name, false)
		if err != nil {
			return "", err
		}
		if info.Size() != expected {
			return "", fmt.Errorf("invalid size for %s", name)
		}
		data, err := os.ReadFile(filepath.Join(root, name))
		return string(data), err
	}
	const board = "diamond-tablet\narm\n"
	if name, err := readMarker("etc/diamond-apps-board", int64(len(board))); err != nil || name != board {
		return "", errors.New("expected the Diamond tablet ARM32 apps marker")
	}
	if _, err := os.Lstat(filepath.Join(root, "etc/diamond-apps-kernel")); !errors.Is(err, fs.ErrNotExist) {
		return "", errors.New("unexpected kernel marker in shared tablet apps")
	}
	id, err := readMarker("etc/diamond-apps-release", 65)
	if err != nil || !strings.HasSuffix(id, "\n") || !hexDigest(id[:64]) {
		return "", errors.New("invalid J13 apps release ID")
	}
	if _, err := plainEntry(root, appsRuntime, true); err != nil {
		return "", err
	}
	info, err := plainEntry(root, appsSupervisor, false)
	if err != nil || info.Mode().Perm()&0111 == 0 {
		return "", errors.New("missing J13 app supervisor")
	}
	// Only the supervisor is shared. The dashboard and device helpers
	// always come from the J13 boot ramdisk.
	if entries, err := os.ReadDir(filepath.Join(root, filepath.Dir(appsSupervisor))); err != nil || len(entries) != 1 {
		return "", errors.New("unexpected binaries in shared tablet apps")
	}
	f, err := os.Open(filepath.Join(root, appsSupervisor))
	if err != nil {
		return "", err
	}
	defer f.Close()
	var header [52]byte
	if _, err := io.ReadFull(f, header[:]); err != nil || string(header[:7]) != "\x7fELF\x01\x01\x01" ||
		(header[16] != 2 && header[16] != 3) || header[17] != 0 || header[18] != 40 || header[19] != 0 {
		return "", errors.New("app supervisor must be ARM32 ELF")
	}
	return id[:64], nil
}

func appsMediaPin(root fs.FS) (appsPin, error) {
	version := attribute(root, "etc/j13-version")
	if !isGS702C(root) || !strings.HasPrefix(version, "Linux version 3.4.0+ ") || version != attribute(root, "proc/version") ||
		attribute(root, "sys/class/block/actd/dev") != "93:24" ||
		attribute(root, "sys/class/block/actd/size") != strconv.Itoa(actdSectors) ||
		attribute(root, "sys/class/block/loop0/dev") != "7:0" {
		return appsPin{}, errors.New("unexpected J13 kernel, userdata geometry or loop device")
	}
	// A standalone apps install carries its own ARM32 version and extent.
	// Only an absent pin selects this mode. Never ignore a broken binding.
	var pin appsPin
	pinned, err := fs.ReadFile(root, "etc/j13-apps")
	if err == nil {
		pin, err = parseAppsPin(string(pinned))
		if err != nil {
			return appsPin{}, err
		}
	} else if !errors.Is(err, fs.ErrNotExist) {
		return appsPin{}, err
	}
	mounts, err := fs.ReadFile(root, "proc/self/mountinfo")
	if err != nil {
		return appsPin{}, err
	}
	useVault := attribute(root, "run/diamond-j13-vault-storage") == "actd"
	foundVault := false
	for _, line := range strings.Split(string(mounts), "\n") {
		fields := strings.Fields(line)
		if useVault && !foundVault && len(fields) >= 10 && fields[2] == "93:24" &&
			fields[3] == "/" && fields[4] == privateData && fields[len(fields)-3] == "ext4" {
			foundVault = true
			continue
		}
		if len(fields) > 4 && (fields[2] == "93:24" || fields[2] == "7:0") {
			return appsPin{}, errors.New("J13 userdata or loop0 is already mounted")
		}
	}
	if useVault && !foundVault {
		return appsPin{}, errors.New("J13 private userdata mount missing")
	}
	return pin, nil
}
