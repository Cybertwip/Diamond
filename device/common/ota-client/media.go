// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package main

import (
	"context"
	"errors"
	"fmt"
	"io"
	"os"
	"path/filepath"
	"regexp"
	"runtime"
	"strings"
	"syscall"
)

var (
	deviceNode = regexp.MustCompile(`^/dev/[a-zA-Z0-9_-]+$`)
	usbBus     = regexp.MustCompile(`/usb[0-9]+/`)
	sdDisk     = regexp.MustCompile(`/(mmcblk[0-9]+)(/mmcblk[0-9]+p[0-9]+)?$`)
)

const (
	j36StockBytes    = 1200 << 20
	j36ExpandedBytes = 1712 << 20
)

// Only PID 1's bounded apps loop identifies an expanded J36 installation.
// Missing or unexpected geometry keeps the original ANDROID limit.
func j36AppsCapacity(marker, blockRoot string) int64 {
	data, err := os.ReadFile(marker)
	number, ok := strings.CutPrefix(strings.TrimSuffix(string(data), "\n"), "/dev/loop")
	if err != nil || !ok {
		return j36StockBytes
	}
	if _, err := decimal(number); err != nil {
		return j36StockBytes
	}
	// Linux reports block device sizes in 512-byte sectors.
	sectors, err := readDecimal(filepath.Join(blockRoot, "loop"+number, "size"))
	if err == nil && sectors == j36ExpandedBytes/512 {
		return j36ExpandedBytes
	}
	return j36StockBytes
}

// Reading the installed device is an optimization only. Never follow a
// symlink, probe arbitrary devices or request a writable descriptor.
func openInstalled() *os.File {
	marker, err := os.ReadFile(appsDevice)
	path := strings.TrimSuffix(string(marker), "\n")
	if err != nil || !deviceNode.MatchString(path) {
		return nil
	}
	info, err := os.Lstat(path)
	if err != nil || info.Mode().Type() != os.ModeDevice {
		return nil
	}
	f, err := os.OpenFile(path, os.O_RDONLY|syscall.O_NONBLOCK|syscall.O_NOFOLLOW, 0)
	if err != nil {
		return nil
	}
	if opened, err := f.Stat(); err != nil || !os.SameFile(info, opened) {
		f.Close()
		return nil
	}
	return f
}

// Match the boot scanner's SD and USB discovery. Never stage on a writable
// directory that only looks like a mount point after the card was removed.
func removable(path string) bool {
	if usbBus.MatchString(path) {
		return true
	}
	if card := sdDisk.FindStringSubmatch(path); card != nil {
		typ, err := os.ReadFile("/sys/class/block/" + card[1] + "/device/type")
		return err == nil && strings.TrimSpace(string(typ)) == "SD"
	}
	return false
}

func updateMount(info string, root, device string) bool {
	escape := strings.NewReplacer("\\", `\134`, " ", `\040`, "\t", `\011`, "\n", `\012`)
	mount := escape.Replace(root)
	for _, line := range strings.Split(info, "\n") {
		left, right, ok := strings.Cut(line, " - ")
		fields, fs := strings.Fields(left), strings.Fields(right)
		if !ok || len(fields) < 6 || len(fs) < 3 || fields[2] != device || fields[3] != "/" ||
			fields[4] != mount || !strings.Contains(","+fields[5]+",", ",rw,") {
			continue
		}
		switch fs[0] {
		case "vfat", "exfat", "ext4", "ntfs3":
			return true
		}
	}
	return false
}

func openMedia(path string) (*os.File, error) {
	if runtime.GOOS != "linux" || path == "/" || !filepath.IsAbs(path) || filepath.Clean(path) != path {
		return nil, errors.New("select the root of a mounted SD card or USB drive")
	}
	if actual, err := filepath.EvalSymlinks(path); err != nil || path != actual {
		return nil, errors.New("the selected drive path contains a link or is unavailable")
	}
	dir, err := openDir(path)
	if err != nil {
		return nil, err
	}
	info, err := dir.Stat()
	if err != nil {
		dir.Close()
		return nil, err
	}
	dev := uint64(info.Sys().(*syscall.Stat_t).Dev)
	number := fmt.Sprintf("%d:%d", dev>>8&0xfff, dev&0xff|dev>>12&0xffffff00)
	mounts, err := os.ReadFile("/proc/self/mountinfo")
	hardware, resolveErr := filepath.EvalSymlinks("/sys/dev/block/" + number)
	if err != nil || resolveErr != nil || !updateMount(string(mounts), path, number) || !removable(hardware) {
		dir.Close()
		return nil, errors.New("a writable SD or USB mount is required")
	}
	return dir, nil
}

func openDir(path string) (*os.File, error) {
	return os.OpenFile(path, os.O_RDONLY|syscall.O_DIRECTORY|syscall.O_NOFOLLOW, 0)
}

// Keep directory lookups anchored to the actual open mounts throughout a
// download, even if the SD watcher detaches and remounts the original path.
func anchor(dir *os.File) string {
	if runtime.GOOS == "linux" {
		return fmt.Sprintf("/proc/self/fd/%d", dir.Fd())
	}
	return dir.Name() // host fixture directories
}

func save(path string, write func(*os.File) error) error {
	return saveWithSync(path, write, nil)
}

// Network imports are private until commit. Overlap a single file's
// sync with receipt of the next file, and drain before verification.
type importSync struct {
	pending <-chan error
}

func (s *importSync) finish() error {
	if s.pending == nil {
		return nil
	}
	err := <-s.pending
	s.pending = nil
	return err
}

func saveWithSync(path string, write func(*os.File) error, syncer *importSync) error {
	f, err := os.OpenFile(path, os.O_WRONLY|os.O_CREATE|os.O_EXCL|syscall.O_NOFOLLOW, 0600)
	if err != nil {
		return err
	}
	if err = write(f); err != nil {
		f.Close()
		return err
	}
	flush := func() error {
		err := f.Sync()
		closeErr := f.Close()
		if err != nil {
			return err
		}
		return closeErr
	}
	if syncer == nil {
		return flush()
	}
	if err = syncer.finish(); err != nil {
		f.Close()
		return err
	}
	done := make(chan error, 1)
	syncer.pending = done
	go func() { done <- flush() }()
	return nil
}

func sameDir(f *os.File) bool {
	fd, err := f.Stat()
	path, e := os.Lstat(f.Name())
	return err == nil && e == nil && path.IsDir() && os.SameFile(fd, path)
}

func (c *client) stage(ctx context.Context, root *os.File, o offer, current *os.File, local installed) error {
	return c.stageFiles(ctx, root, o, local, func(dir string) error {
		return c.download(ctx, dir, o, current)
	})
}

func (c *client) stageFiles(ctx context.Context, root *os.File, o offer, local installed, prepare func(string) error) error {
	if err := syscall.Flock(int(root.Fd()), syscall.LOCK_EX|syscall.LOCK_NB); err != nil {
		return fmt.Errorf("lock update drive: %w", err)
	}
	defer syscall.Flock(int(root.Fd()), syscall.LOCK_UN)
	dest := filepath.Join(anchor(root), "update")
	// The current update stays active until prepare has authenticated the
	// complete replacement, including all of its advertised versions.
	old, err := c.inspectPrevious(ctx, dest, local, true, o.oldestVersion())
	if err != nil {
		return err
	}
	if old != nil {
		defer old.dir.Close()
	}
	temp, err := os.MkdirTemp(anchor(root), ".diamond-ota-")
	if err != nil {
		return err
	}
	dir, err := openDir(temp)
	if err != nil {
		os.Remove(temp)
		return err
	}
	defer dir.Close()
	defer func() {
		if sameDir(dir) {
			_ = os.RemoveAll(temp)
		}
	}()
	fmt.Fprintln(c.progress, "Verifying update files")
	if err := prepare(anchor(dir)); err != nil {
		return err
	}
	if err := c.mark(dir, o); err != nil {
		return err
	}
	if err := dir.Sync(); err != nil {
		return err
	}
	if err := ctx.Err(); err != nil {
		return err
	}
	if !sameDir(root) || !sameDir(dir) {
		return errors.New("the update drive changed during download")
	}
	if err := publish(root, temp, dest, old); err != nil {
		return err
	}
	if err := root.Sync(); err != nil {
		return err
	}
	_, err = io.WriteString(c.progress, "Update ready for restart\n")
	return err
}
