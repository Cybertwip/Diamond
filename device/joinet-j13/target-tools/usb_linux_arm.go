// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
//go:build linux && arm

package main

import (
	"context"
	"errors"
	"os"
	"os/exec"
	"syscall"
	"time"
	"unsafe"
)

func openSerial() (*os.File, error) {
	f, err := os.OpenFile("/dev/ttyGS0", os.O_RDWR|syscall.O_NONBLOCK|syscall.O_NOCTTY|syscall.O_NOFOLLOW, 0)
	if err != nil {
		return nil, err
	}
	info, err := f.Stat()
	if err != nil || info.Mode()&os.ModeCharDevice == 0 {
		f.Close()
		return nil, errors.New("no serial function")
	}
	var t syscall.Termios
	t.Cflag = syscall.B115200 | syscall.CS8 | syscall.CREAD | syscall.CLOCAL
	t.Cc[syscall.VMIN] = 1
	// Use SyscallConn so Go preserves the non-blocking fd and Close
	// interrupts any pending read when the attachment changes.
	raw, err := f.SyscallConn()
	var errno syscall.Errno
	if err == nil {
		err = raw.Control(func(fd uintptr) {
			_, _, errno = syscall.Syscall(syscall.SYS_IOCTL, fd, syscall.TCSETS, uintptr(unsafe.Pointer(&t)))
		})
	}
	if err != nil || errno != 0 {
		f.Close()
		if err != nil {
			return nil, err
		}
		return nil, errno
	}
	return f, nil
}

func runDebug(ctx context.Context, key *string, done chan struct{}) {
	defer close(done)
	for ctx.Err() == nil {
		tty, err := openSerial()
		if os.IsNotExist(err) {
			// The stock kernel can create ttyGS0 only after configuration.
			exec.CommandContext(ctx, "/bin/mdev", "-s").Run()
		}
		if err == nil {
			stop := context.AfterFunc(ctx, func() { tty.Close() })
			serveDebug(ctx, tty, key)
			stop()
			tty.Close()
		}
		select {
		case <-ctx.Done():
			return
		case <-time.After(250 * time.Millisecond):
		}
	}
}

func watchUSB() error {
	if !isGS702C(os.DirFS("/")) {
		return errors.New("unverified J13 USB board")
	}
	var trusted string
	var stop context.CancelFunc
	var done chan struct{}
	s := usbSession{run: usbRun, g: &gadget{root: android}, debug: func(on bool) {
		if on && stop == nil {
			var ctx context.Context
			ctx, stop = context.WithCancel(context.Background())
			done = make(chan struct{})
			go runDebug(ctx, &trusted, done)
		} else if !on && stop != nil {
			stop()
			<-done
			stop = nil
		}
	}}
	for {
		s.tick(time.Now())
		time.Sleep(200 * time.Millisecond)
	}
}
