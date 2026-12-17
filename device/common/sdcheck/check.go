// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
// Package sdcheck validates ext4 before a userspace SD mount. Native ext4
// mounts use the kernel's own recovery and journal handling.
package sdcheck

import (
	"context"
	"encoding/binary"
	"errors"
	"os"
	"os/exec"
	"syscall"
	"time"
)

var (
	ErrNotExt      = errors.New("expected an ext4 Diamond SD card")
	ErrChecking    = errors.New("checking SD filesystem")
	ErrJournal     = errors.New("SD journal needs recovery")
	ErrRepair      = errors.New("SD filesystem needs repair")
	ErrUnavailable = errors.New("SD filesystem check could not finish")
)

type superblock [1024]byte

// Guard belongs to the slot owner. Discard the result on removal or before
// starting a writer. A read-only mount may reuse it for the transition to
// a writable mount, provided the entire superblock is still identical.
type Guard struct {
	checked *superblock
	cancel  context.CancelFunc
	done    chan error
	result  error
}

func (g *Guard) Reset() {
	if g.cancel != nil {
		g.cancel()
	}
	*g = Guard{}
}

// Running polls without blocking the USB service or reopening a busy disk.
func (g *Guard) Running() bool {
	if g.done != nil {
		select {
		case g.result = <-g.done:
			g.cancel()
			g.cancel, g.done = nil, nil
		default:
			return true
		}
	}
	return false
}

// Check returns ErrChecking while a scan is running. No device may be
// mounted until Check validates the device again and returns nil.
func (g *Guard) Check(path, tools string) error {
	if g.Running() {
		return ErrChecking
	}
	// O_EXCL also excludes a mounted partition on the same disk. Pass this
	// read-only descriptor to the checker instead of reopening a slot name.
	f, err := os.OpenFile(path, os.O_RDONLY|syscall.O_NOFOLLOW|syscall.O_EXCL, 0)
	if err != nil {
		g.Reset()
		return err
	}
	defer f.Close()
	var sb superblock
	if _, err := f.ReadAt(sb[:], 1024); err != nil {
		g.Reset()
		return err
	}
	if g.checked != nil && sb == *g.checked {
		return g.result
	}
	g.Reset()
	if binary.LittleEndian.Uint16(sb[56:]) != 0xef53 {
		return ErrNotExt
	}
	if binary.LittleEndian.Uint32(sb[96:])&4 != 0 { // EXT3_FEATURE_INCOMPAT_RECOVER
		return ErrJournal
	}
	switch binary.LittleEndian.Uint16(sb[58:]) {
	case 1: // EXT2_VALID_FS
		return nil
	case 0: // interrupted unmount, no explicit filesystem error
	default:
		return ErrRepair
	}

	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Minute)
	cmd := exec.CommandContext(ctx, tools+"/ld-linux-armhf.so.3", "--library-path", tools,
		tools+"/e2fsck", "-fn", "/proc/self/fd/3")
	cmd.ExtraFiles = []*os.File{f}
	// Discard all diagnostic text. It can contain private filenames.
	done := make(chan error, 1)
	g.checked, g.cancel, g.done = &sb, cancel, done
	if err := cmd.Start(); err != nil {
		cancel()
		g.cancel, g.done, g.result = nil, nil, ErrUnavailable
		return g.result
	}
	go func() {
		err := cmd.Wait()
		if err == nil {
			done <- nil
		} else if cmd.ProcessState.ExitCode() == 4 { // uncorrected filesystem errors
			done <- ErrRepair
		} else {
			done <- ErrUnavailable
		}
	}()
	return ErrChecking
}
