// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
//go:build linux && arm

package main

import (
	"errors"
	"fmt"
	"os"
	"os/exec"
	"strconv"
	"syscall"
	"time"

	"diamond/sdcheck"
)

// The USB worker owns the outer ext4 filesystem. Windows and the USB
// host take turns writing FAT. The dashboard reads directories directly
// in both modes, so it cannot write back stale allocation tables.
type sdLibrary struct {
	detect           func() sdCard
	tools, root, run string
	physical, image  sdCard
	check            sdcheck.Guard
	done             chan struct{}
	writing          bool
	exported         bool
	profiles         sdcheck.ProfileLease
	seeding          bool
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
	if err := l.check.Check(card.path, l.tools); err != nil {
		return sdCard{}, err
	}
	if card != l.detect() {
		l.check.Reset()
		return sdCard{}, errors.New("SD card changed during check")
	}
	opts := "nodev,nosuid,noexec,noatime"
	if !write {
		opts += ",ro,norecovery"
	} else {
		l.check.Reset()
		// The non-root Android and Windows processes get only their own
		// private binds. Enforce the ext4 UID and mode on every access.
		opts += ",allow_other,default_permissions"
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
			// Preserve the worker exit across remount attempts. Never send
			// filesystem diagnostics containing filenames to USB Debug.
			if exit, ok := err.(*exec.ExitError); ok {
				reason := fmt.Sprintf("exit %d", exit.ExitCode())
				if status, ok := exit.Sys().(syscall.WaitStatus); ok && status.Signaled() {
					reason = fmt.Sprintf("signal %d", status.Signal())
				}
				_ = publishRadio(l.run+"worker-error", fmt.Sprintf("writable=%t %s\n", write, reason))
			}
			fmt.Fprintln(os.Stderr, "SD reader:", err)
		}
	}()
	for i := 0; i < 150; i++ {
		if l.mounted() {
			if l.seeding && write && card == l.detect() {
				var space syscall.Statfs_t
				if err := syscall.Statfs(l.root, &space); err != nil {
					return sdCard{}, err
				}
				sectors := min(uint64(space.Bavail)*uint64(space.Bsize)/1024, uint64(0xffffffff))
				seed := exec.Command("/opt/diamond/bin/dashboard", "--seed-sd-library", strconv.FormatUint(sectors*512, 10))
				seed.Stderr = os.Stderr
				if err := seed.Run(); err != nil {
					return sdCard{}, err
				}
			}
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
	os.Remove(l.run + "profiles")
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
	if card != l.physical {
		l.check.Reset()
		l.retry = time.Time{}
		os.Remove(l.run + "offer")
		os.Remove(l.run + "initialize")
	}
	if card == l.physical {
		if l.image.path != "" {
			select {
			case <-l.done:
			default:
				return l.image
			}
		} else if card.path == "" || time.Now().Before(l.retry) {
			return sdCard{}
		} else if _, err := os.Stat(l.run + "offer"); err == nil {
			// Leave an uninitialized card closed until the user confirms.
			l.retry = time.Now().Add(15 * time.Second)
			return sdCard{}
		}
	}
	if l.writing || l.check.Running() {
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
		if errors.Is(err, sdcheck.ErrChecking) {
			// Keep USB and input responsive while the checker owns the slot.
			// Poll on the next normal probe, without an initialization offer.
			publishRadio(l.run+"status", err.Error()+"\n")
			return sdCard{}
		}
		if err == nil {
			// Dashboard runs in init's namespace. Publish only this fixed image.
			err = os.Symlink(fmt.Sprintf("/proc/%d/root%s", os.Getpid(), image.path), l.run+"image")
		}
		if err == nil {
			err = publishRadio(l.run+"browsing", fmt.Sprintln(time.Now().UnixNano()))
		}
		if err != nil {
			l.unavailable(errors.Join(err, l.stop()))
			if errors.Is(err, sdcheck.ErrNotExt) && l.done == nil && !l.mounted() && card == l.detect() {
				if data, err := exec.Command("/opt/diamond/bin/dashboard", "--sd-offer", card.path).Output(); err == nil && card == l.detect() {
					publishRadio(l.run+"offer", string(data))
					publishRadio(l.run+"status", "SD card needs initialization\n")
				}
			}
		} else {
			l.image = image
			publishRadio(l.run+"status", "public FAT32 ready\n")
		}
	}
	return l.image
}

// Run in the storage owner, serialized with gadget selection and app grants.
// Never carry the UI's confirmation across a disconnect or a new probe.
func (l *sdLibrary) initialize() {
	if _, err := os.Stat(l.run + "initialize"); err != nil {
		return
	}
	defer os.Remove(l.run + "initialize")
	card := l.physical
	if card.path == "" || l.done != nil || l.mounted() || l.requested() || l.exported || l.writing || l.profiles.Held() ||
		card != l.detect() || field(l.run+"offer") == "unavailable" || field(l.run+"offer") != field(l.run+"initialize") {
		publishRadio(l.run+"result", "SD card changed or busy. Initialization cancelled.\n")
		return
	}
	if publishRadio(l.run+"formatting", "1\n") != nil {
		return
	}
	defer os.Remove(l.run + "formatting")
	defer os.Remove(l.run + "offer")
	l.retry = time.Time{}
	cmd := exec.Command("/opt/diamond/bin/dashboard", "--initialize-sd", card.path)
	cmd.Stderr = os.Stderr
	if err := cmd.Run(); err != nil || card != l.detect() {
		publishRadio(l.run+"result", "SD initialization failed. Check the card before retrying.\n")
		return
	}
	l.seeding = true
	_, err := l.start(card, true)
	l.seeding = false
	if err = errors.Join(err, l.stop()); err != nil || card != l.detect() {
		fmt.Fprintln(os.Stderr, "SD setup:", err)
		publishRadio(l.run+"result", "SD formatted. Could not prepare the public library.\n")
		return
	}
	os.Remove(l.run + "offer")
	if l.probe().path != "" {
		publishRadio(l.run+"result", "SD card initialized. DIAMOND is ready.\n")
	} else {
		publishRadio(l.run+"result", "SD formatted. The library could not be opened.\n")
	}
}

func (l *sdLibrary) writable(image sdCard, write bool) error {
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
	// A power transition must finish with the writer closed. If shutdown
	// is cancelled the normal USB poll will resume read-only browsing.
	if _, err := os.Stat(usbRun + "shutdown"); os.IsNotExist(err) {
		l.probe()
	}
	return nil
}

// Each supervisor holds a shared lock from before unshare through teardown.
// Only the last exit releases the card, including after a crashed client.
func (l *sdLibrary) requested() bool {
	f, err := os.OpenFile(l.run+"lease", os.O_RDONLY|syscall.O_NOFOLLOW|syscall.O_NONBLOCK, 0)
	if err != nil {
		return false
	}
	defer f.Close()
	st, err := f.Stat()
	if err != nil || !st.Mode().IsRegular() || st.Sys().(*syscall.Stat_t).Uid != 0 || st.Mode().Perm()&0022 != 0 {
		return false
	}
	return syscall.Flock(int(f.Fd()), syscall.LOCK_EX|syscall.LOCK_NB) == syscall.EWOULDBLOCK
}

// When the SD is already open for PC Mode, sharing the private profiles
// must not detach the public LUN. The computer owns the FAT image alone.
func (l *sdLibrary) share(image sdCard, on bool) error {
	if on {
		if image.path == "" || image != l.probe() || l.exported {
			return errors.New("SD card changed")
		}
		if !l.writing {
			if err := l.writable(image, true); err != nil {
				return err
			}
		}
		l.exported = true
		publishRadio(l.run+"status", "PC transfers enabled\n")
		return nil
	}
	if l.profiles.Held() && l.requested() {
		if l.exported {
			syscall.Sync()
		}
		l.exported = false
		publishRadio(l.run+"status", "public FAT32 ready\n")
		return nil
	}
	if err := l.profiles.Release(l.revokeProfiles, func() error { return l.writable(sdCard{}, false) }); err != nil {
		return err
	}
	l.exported = false
	return nil
}

// Keep the grant pinned to this mount for the entire app lifetime.
// Removal invalidates it. A new card must wait for a fresh launch.
func (l *sdLibrary) revokeProfiles() { os.Remove(l.run + "profiles") }

func (l *sdLibrary) closeProfileMount() error {
	if !l.exported && l.writing {
		return l.writable(sdCard{}, false)
	}
	return nil
}

func (l *sdLibrary) closeProfiles() error {
	if l.requested() {
		return errors.New("Waiting for the SD application to close")
	}
	return l.profiles.Release(l.revokeProfiles, func() error {
		if l.exported {
			return errors.New("Waiting for the USB disk to close")
		}
		if err := l.stop(); err != nil {
			return err
		}
		l.writing = false
		l.image = sdCard{}
		return nil
	})
}

func (l *sdLibrary) profileTick() {
	if err := l.profiles.Tick(l.requested(), l.writing && !l.exported,
		func() bool { return l.probe().path != "" }, l.acquireProfiles, l.revokeProfiles, l.closeProfileMount); err != nil {
		fmt.Fprintln(os.Stderr, "Closing SD profiles:", err)
	}
}

func (l *sdLibrary) acquireProfiles() bool {
	// A previous unmount may have succeeded while the worker was still
	// flushing. Finish waiting before trying to open the same block device.
	if l.writing && !l.mounted() {
		if l.exported || l.closeProfileMount() != nil {
			return false
		}
	}
	image := l.probe()
	if image.path == "" {
		return false
	}
	if !l.writing {
		if err := l.writable(image, true); err != nil {
			return false
		}
	}
	// The supervisor checks the live FUSE device number before and
	// after unsharing. Never grant access on a changed or failed mount.
	var st syscall.Stat_t
	if syscall.Stat(l.root, &st) != nil || !l.mounted() || l.probe() != image {
		return false
	}
	major := (st.Dev >> 8) & 0xfff
	minor := st.Dev&255 | (st.Dev>>12)&0xfff00
	marker := l.run + "profiles"
	if err := publishRadio(marker, fmt.Sprintf("%d:%d\n", major, minor)); err != nil {
		fmt.Fprintln(os.Stderr, "Publishing SD profiles:", err)
		return false
	} else if err = os.Chmod(marker, 0644); err != nil {
		os.Remove(marker)
		fmt.Fprintln(os.Stderr, "Publishing SD profiles:", err)
		return false
	}
	return true
}
