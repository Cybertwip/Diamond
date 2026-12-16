// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
//go:build linux && arm

package main

import (
	"errors"
	"fmt"
	"os"
	"os/exec"
	"syscall"
	"time"
)

// The USB worker is the sole owner of the outer ext4 filesystem. Only the
// host mounts FAT. The dashboard uses the shared, read-only FAT directory
// reader in both modes, so it cannot write back stale allocation tables.
type sdLibrary struct {
	detect           func() sdCard
	tools, root, run string
	physical, image  sdCard
	done             chan struct{}
	writing          bool
	retry            time.Time
}

func (l *sdLibrary) mounted() bool {
	var st syscall.Statfs_t
	return syscall.Statfs(l.root, &st) == nil && st.Type == 0x65735546 // FUSE_SUPER_MAGIC
}

func (l *sdLibrary) stop() error {
	if l.done == nil {
		return nil
	}
	// A scan closes its file between directories. Allow current readers to
	// finish. Never force a writable filesystem off a live gadget.
	var err error
	for i := 0; i < 60; i++ {
		err = syscall.Unmount(l.root, 0)
		if err != syscall.EBUSY {
			break
		}
		time.Sleep(25 * time.Millisecond)
	}
	if err != nil && err != syscall.EINVAL && err != syscall.ENOENT {
		return err
	}
	select {
	case <-l.done:
		l.done = nil
		return nil
	case <-time.After(4 * time.Second):
		return errors.New("SD filesystem is still closing")
	}
}

func (l *sdLibrary) start(card sdCard, write bool) (sdCard, error) {
	// fuse2fs opens the block device exclusively, including in read-only
	// mode. A second raw mount from an app would conflict with that lease.
	if l.done != nil || l.mounted() || card != l.detect() {
		return sdCard{}, errors.New("SD slot changed or busy")
	}
	if err := cleanCard(card.path); err != nil {
		return sdCard{}, err
	}
	opts := "nodev,nosuid,noexec,noatime"
	if !write {
		opts += ",ro,norecovery"
	}
	// Use a single FUSE worker. The multithreaded shutdown path depends
	// on libgcc's pthread cancellation runtime, absent from the ramdisk.
	cmd := exec.Command(l.tools+"/ld-linux-armhf.so.3", "--library-path", l.tools, l.tools+"/fuse2fs", "-f", "-s", "-o", opts, card.path, l.root)
	cmd.Stdout, cmd.Stderr = os.Stderr, os.Stderr
	if err := cmd.Start(); err != nil {
		return sdCard{}, err
	}
	done := make(chan struct{})
	l.done = done
	go func() {
		defer close(done)
		if err := cmd.Wait(); err != nil {
			fmt.Fprintln(os.Stderr, "SD reader:", err)
		}
	}()
	for i := 0; i < 150; i++ {
		if l.mounted() {
			path, err := publicImage(l.root, write)
			if err != nil {
				return sdCard{}, err
			}
			if card != l.detect() {
				return sdCard{}, errors.New("SD card changed during mount")
			}
			return sdCard{path, card.cid}, nil
		}
		select {
		case <-done:
			return sdCard{}, errors.New("SD filesystem unavailable")
		case <-time.After(20 * time.Millisecond):
		}
	}
	// No mount was made. Stop a delayed startup before reusing the path.
	cmd.Process.Signal(syscall.SIGTERM)
	return sdCard{}, errors.New("SD mount timed out")
}

func (l *sdLibrary) unavailable(err error) {
	l.image = sdCard{}
	os.Remove(l.run + "browsing")
	os.Remove(l.run + "image")
	if err == nil {
		os.Remove(l.run + "library-error")
		publishRadio(l.run+"status", "no card\n")
		return
	}
	fmt.Fprintln(os.Stderr, "SD:", err)
	publishRadio(l.run+"status", err.Error()+"\n")
	publishRadio(l.run+"library-error", "unavailable\n")
	l.retry = time.Now().Add(15 * time.Second)
}

// Called also during the final pre-enable check. On removal, disconnect
// mass storage before attempting to unmount or discover a replacement.
func (l *sdLibrary) probe() sdCard {
	card := l.detect()
	if card == l.physical {
		if l.image.path != "" {
			select {
			case <-l.done:
			default:
				return l.image
			}
		} else if card.path == "" || time.Now().Before(l.retry) {
			return sdCard{}
		}
	}
	if l.writing {
		return sdCard{}
	}
	l.unavailable(nil)
	if err := l.stop(); err != nil {
		l.unavailable(err)
		return sdCard{}
	}
	l.physical = card
	if card.path != "" {
		image, err := l.start(card, false)
		if err == nil {
			// Dashboard runs in init's namespace. Publish only this fixed image.
			err = os.Symlink(fmt.Sprintf("/proc/%d/root%s", os.Getpid(), image.path), l.run+"image")
		}
		if err == nil {
			err = publishRadio(l.run+"browsing", fmt.Sprintln(time.Now().UnixNano()))
		}
		if err != nil {
			l.unavailable(errors.Join(err, l.stop()))
		} else {
			l.image = image
			publishRadio(l.run+"status", "public FAT32 ready\n")
		}
	}
	return l.image
}

func (l *sdLibrary) share(image sdCard, write bool) error {
	if write && (l.writing || image.path == "" || image != l.probe()) {
		return errors.New("SD card changed")
	}
	if err := publishRadio(l.run+"switching", "1\n"); err != nil {
		return err
	}
	defer os.Remove(l.run + "switching")
	if err := l.stop(); err != nil {
		return err
	}
	l.writing = false
	if write {
		current, err := l.start(l.physical, true)
		if err == nil && current == image {
			l.writing = true
			publishRadio(l.run+"status", "PC transfers enabled\n")
			return nil
		}
		if err == nil {
			err = errors.New("SD image changed")
		}
		l.unavailable(errors.Join(err, l.stop()))
		l.retry = time.Time{}
		l.probe()
		return err
	}
	l.image = sdCard{}
	l.retry = time.Time{}
	l.probe()
	return nil
}
