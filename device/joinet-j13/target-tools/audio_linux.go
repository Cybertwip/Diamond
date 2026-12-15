// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package main

import (
	_ "embed"
	"errors"
	"fmt"
	"io"
	"io/fs"
	"net"
	"os"
	"path/filepath"
	"syscall"
	"time"
	"unsafe"
)

//go:embed j13-alsa.conf
var alsaOverride []byte

const (
	actsndPath = "/dev/actsnd"
	actsndRdev = 14 << 8
	alsaConf   = "usr/share/alsa/alsa.conf"
)

type actsndFile struct{ *os.File }

func (f actsndFile) set(request uintptr, value int32) error {
	_, _, errno := syscall.Syscall(syscall.SYS_IOCTL, f.Fd(), request, uintptr(unsafe.Pointer(&value)))
	if errno != 0 {
		return errno
	}
	return nil
}

func actsndNode(info os.FileInfo) bool {
	st, ok := info.Sys().(*syscall.Stat_t)
	return ok && info.Mode()&os.ModeCharDevice != 0 && st.Rdev == actsndRdev
}

// Major 14 is also used by generic OSS. Require the stock Actions class
// and its exact device number before opening anything, even after mdev.
func openActions(root fs.FS) (audioDevice, error) {
	if attribute(root, "sys/class/actsnd/actsnd/dev") != "14:0" {
		return nil, errors.New("missing actsnd 14:0, check atc260x_audio and sndrv in modules.log")
	}
	info, err := os.Lstat(actsndPath)
	if errors.Is(err, fs.ErrNotExist) {
		// This kernel does not always have devtmpfs enabled.
		if err = syscall.Mknod(actsndPath, syscall.S_IFCHR|0600, actsndRdev); err != nil && !errors.Is(err, fs.ErrExist) {
			return nil, err
		}
		info, err = os.Lstat(actsndPath)
	}
	if err != nil {
		return nil, err
	}
	if !actsndNode(info) {
		return nil, errors.New("unexpected /dev/actsnd device")
	}
	// The vendor's open handler maps mode 1 to capture. O_RDWR selects
	// playback on this ABI. No reads are issued or exposed to apps.
	f, err := os.OpenFile(actsndPath, os.O_RDWR|syscall.O_NOFOLLOW, 0)
	if err != nil {
		return nil, err
	}
	if info, err = f.Stat(); err != nil || !actsndNode(info) {
		f.Close()
		return nil, errors.New("actsnd changed during open")
	}
	return actsndFile{f}, nil
}

// Use the same FIFO inode across service restarts, including for apps with
// a private /run. The playback endpoint is write-only to unprivileged UIDs.
func prepareAudioFIFO(dir string) error {
	if err := os.MkdirAll(dir, 0755); err != nil {
		return err
	}
	if err := os.Chmod(dir, 0755); err != nil {
		return err
	}
	path := filepath.Join(dir, "pcm")
	if err := syscall.Mkfifo(path, 0600); err != nil && !errors.Is(err, fs.ErrExist) {
		return err
	}
	info, err := os.Lstat(path)
	if err != nil || info.Mode()&os.ModeNamedPipe == 0 {
		return errors.New("expected a J13 audio pipe")
	}
	return os.Chmod(path, 0622)
}

// Overlay the existing runtime's ALSA configuration in RAM. The shared
// apps image stays read-only and no other board receives this override.
func bindAppAudio(runtime string) (func(), error) {
	const view = "/run/j13-audio-view"
	const config = audioDir + "/alsa.conf"
	var mounted []string
	cleanup := func() {
		for i := len(mounted) - 1; i >= 0; i-- {
			syscall.Unmount(mounted[i], 0)
		}
	}
	if err := prepareAudioFIFO(audioDir); err != nil {
		return nil, err
	}
	info, err := plainEntry(runtime, alsaConf, false)
	if err != nil || info.Size() > 128*1024 || info.Size() == 0 {
		return nil, errors.New("missing or invalid runtime ALSA configuration")
	}
	dst := filepath.Join(runtime, alsaConf)
	original, err := os.ReadFile(dst)
	if err != nil {
		return nil, err
	}
	if err = os.WriteFile(config, append(append(original, '\n'), alsaOverride...), 0600); err != nil {
		return nil, err
	}
	if err = os.Chmod(config, 0644); err != nil {
		return nil, err
	}

	// Media apps inherit /run from the supervisor. Restricted app
	// namespaces (e.g. NeoGeo) get only the pipe, never the control socket.
	if _, err = plainEntry(runtime, "run", true); err != nil {
		return nil, err
	}
	for _, dir := range []string{view, view + "/diamond-audio"} {
		if err = os.MkdirAll(dir, 0755); err != nil {
			return nil, err
		}
		if err = os.Chmod(dir, 0755); err != nil {
			return nil, err
		}
	}
	alias := view + "/diamond-audio/pcm"
	if err = os.Link(audioFIFO, alias); err != nil {
		a, e1 := os.Lstat(audioFIFO)
		b, e2 := os.Lstat(alias)
		if e1 != nil || e2 != nil || !os.SameFile(a, b) {
			return nil, err
		}
	}
	for _, pair := range [][2]string{{view, filepath.Join(runtime, "run")}, {config, dst}} {
		if err = syscall.Mount(pair[0], pair[1], "", syscall.MS_BIND, ""); err != nil {
			cleanup()
			return nil, err
		}
		mounted = append(mounted, pair[1])
		const flags = syscall.MS_BIND | syscall.MS_REMOUNT | syscall.MS_RDONLY | syscall.MS_NOSUID | syscall.MS_NODEV | syscall.MS_NOEXEC
		if err = syscall.Mount("", pair[1], "", flags, ""); err != nil {
			cleanup()
			return nil, err
		}
	}
	return cleanup, nil
}

// The driver accepts whole 512-frame fragments. Bound the final partial
// fragment so a short effect never leaks into a later application's audio.
func readAudioBlock(f *os.File, b *audioBlock) error {
	n, err := f.Read(b[:])
	if err != nil || n == len(b) {
		return err
	}
	if err = f.SetReadDeadline(time.Now().Add(3 * audioPeriod)); err != nil {
		return err
	}
	m, err := io.ReadFull(f, b[n:])
	if reset := f.SetReadDeadline(time.Time{}); reset != nil {
		return reset
	}
	if errors.Is(err, os.ErrDeadlineExceeded) {
		clear(b[(n+m)&^3:])
		return nil
	}
	return err
}

func watchAudio(root fs.FS) error {
	version := attribute(root, "etc/j13-version")
	if !isGS702C(root) || version == "" || version != attribute(root, "proc/version") {
		return errors.New("expected the matched GS702C kernel")
	}
	return serveAudio(root, func() (audioDevice, error) { return openActions(root) })
}

func serveAudio(root fs.FS, open func() (audioDevice, error)) error {
	if err := prepareAudioFIFO(audioDir); err != nil {
		return err
	}
	f, err := os.OpenFile(audioFIFO, os.O_RDWR|syscall.O_NONBLOCK|syscall.O_NOFOLLOW, 0)
	if err != nil {
		return err
	}
	defer f.Close()
	// Keep the FIFO short so a volume or route change takes effect quickly.
	raw, err := f.SyscallConn()
	if err != nil {
		return err
	}
	raw.Control(func(fd uintptr) {
		syscall.Syscall(syscall.SYS_FCNTL, fd, syscall.F_SETPIPE_SZ, uintptr(4*len(audioBlock{})))
	})
	if err = os.Remove(audioSocket); err != nil && !errors.Is(err, fs.ErrNotExist) {
		return err
	}
	listener, err := net.Listen("unixpacket", audioSocket)
	if err != nil {
		return err
	}
	defer listener.Close()
	if err = os.Chmod(audioSocket, 0600); err != nil {
		return err
	}
	blocks := make(chan audioBlock)
	commands := make(chan net.Conn)
	failed := make(chan error, 2)
	done := make(chan struct{})
	defer close(done)
	go func() {
		for {
			var b audioBlock
			if err := readAudioBlock(f, &b); err != nil {
				failed <- err
				return
			}
			select {
			case blocks <- b:
			case <-done:
				return
			}
		}
	}()
	go func() {
		for {
			c, err := listener.Accept()
			if err != nil {
				failed <- err
				return
			}
			select {
			case commands <- c:
			case <-done:
				c.Close()
				return
			}
		}
	}()
	p := audioPlayer{open: open}
	defer p.close()
	p.Gain = 42
	p.Route = audioRoute(root)
	p.prepare()
	var previous audioStatus
	tick := time.NewTicker(200 * time.Millisecond)
	defer tick.Stop()
	for {
		if err = p.status(&previous); err != nil {
			return fmt.Errorf("audio status: %w", err)
		}
		select {
		case err := <-failed:
			return err
		case c := <-commands:
			p.route(audioRoute(root))
			p.command(c, &previous)
		case b := <-blocks:
			if !p.Playing {
				p.route(audioRoute(root))
			}
			if err = p.play(&b); err != nil {
				// Keep failed playback paced so SDL cannot spin and the
				// app can still handle Stop or Exit when the card is gone.
				time.Sleep(audioPeriod)
			}
		case now := <-tick.C:
			p.route(audioRoute(root))
			if p.device != nil && now.Sub(p.last) > 400*time.Millisecond {
				p.close()
			}
			if !p.Available && !now.Before(p.retry) {
				p.prepare()
			}
		}
	}
}
