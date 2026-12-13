// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package main

import (
	"crypto/sha256"
	"encoding/hex"
	"errors"
	"fmt"
	"io"
	"io/fs"
	"os"
	"path/filepath"
	"strconv"
	"strings"
)

const (
	appsFilename   = "diamond/diamond-apps.img"
	appsRuntime    = "opt/diamond/runtime"
	appsSupervisor = "opt/diamond/bin/diamond-app-supervisor"
	appsAlignment  = 1 << 20
	actdSectors    = 13221888
)

type appsPin struct {
	sha256 string
	size   int64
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
	return appsPin{lines[0], size}, nil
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

// Keep the verified file open until LOOP_SET_FD. The loop device is given
// this same descriptor, never a second lookup of a filename from Android.
func verifiedImage(root string, pin appsPin) (*os.File, error) {
	info, err := plainEntry(root, appsFilename, false)
	if err != nil {
		return nil, err
	}
	if info.Size() != pin.size {
		return nil, errors.New("J13 apps image has the wrong size")
	}
	f, err := os.Open(filepath.Join(root, appsFilename))
	if err != nil {
		return nil, err
	}
	opened, err := f.Stat()
	if err != nil || !os.SameFile(info, opened) {
		f.Close()
		return nil, errors.New("J13 apps image changed while opening")
	}
	// The stock J13 kernel mounts only the ext4 prefix. Authenticate the
	// shared image's entire hash tree and alignment padding here as well.
	h := sha256.New()
	n, err := io.CopyBuffer(h, io.LimitReader(f, pin.size+1), make([]byte, 256*1024))
	if err != nil || n != pin.size || hex.EncodeToString(h.Sum(nil)) != pin.sha256 {
		f.Close()
		return nil, errors.New("J13 apps image failed whole-file SHA256 verification")
	}
	return f, nil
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
	if m, err := plainEntry(root, "etc/diamond-apps.sha256", false); err != nil || m.Size() == 0 {
		return "", errors.New("missing J13 apps manifest")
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
	pinned, err := fs.ReadFile(root, "etc/j13-apps")
	if err != nil {
		return appsPin{}, err
	}
	pin, err := parseAppsPin(string(pinned))
	if err != nil {
		return appsPin{}, err
	}
	mounts, err := fs.ReadFile(root, "proc/self/mountinfo")
	if err != nil {
		return appsPin{}, err
	}
	for _, line := range strings.Split(string(mounts), "\n") {
		fields := strings.Fields(line)
		if len(fields) > 4 && (fields[2] == "93:24" || fields[2] == "7:0") {
			return appsPin{}, errors.New("J13 userdata or loop0 is already mounted")
		}
	}
	return pin, nil
}
