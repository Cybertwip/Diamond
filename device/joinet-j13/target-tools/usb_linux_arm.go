// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
//go:build linux && arm

package main

import (
	"context"
	"errors"
	"fmt"
	"os"
	"os/exec"
	"strconv"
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
	g := gadget{root: android}
	var token, mode, trusted string
	var lost time.Time
	var stop context.CancelFunc
	var done chan struct{}
	publish := func(name, value string) {
		if err := publishRadio(usbRun+name, value+"\n"); err != nil {
			fmt.Fprintln(os.Stderr, err)
		}
	}
	switchMode := func(next string) error {
		if stop != nil {
			stop()
			<-done
			stop = nil
		}
		if err := g.configure(next); err != nil {
			return err
		}
		if next == "debug" || next == "standard" {
			for i := 0; i < 10; i++ {
				if stat, e := os.Stat("/dev/ttyGS0"); e == nil && stat.Mode()&os.ModeCharDevice != 0 {
					break
				}
				exec.Command("/bin/mdev", "-s").Run()
				time.Sleep(100 * time.Millisecond)
			}
			if stat, e := os.Stat("/dev/ttyGS0"); e != nil || stat.Mode()&os.ModeCharDevice == 0 {
				return errors.New("J13 ACM port missing")
			}
		}
		mode = next
		publish("mode-state", mode)
		publish("debug-available", "enabled")
		lost = time.Time{}
		return nil
	}
	// The UDC and mdev can finish probing well after init starts us. Retry
	// the passive gadget only. Never re-enter a privileged mode on recovery.
	restore := func() {
		for _, name := range []string{"mode-request", "attachment", "mode-state", "debug-available"} {
			os.Remove(usbRun + name)
		}
		token = ""
		last := ""
		for {
			err := switchMode("standard")
			if err == nil {
				publish("mode-error", "")
				return
			}
			if err.Error() != last {
				last = err.Error()
				fmt.Fprintln(os.Stderr, err)
				publish("mode-error", "USB waiting for driver: "+last)
			}
			time.Sleep(2 * time.Second)
		}
	}
	restore()
	for {
		time.Sleep(200 * time.Millisecond)
		state := field(android + "state")
		connected := state == "CONFIGURED" || state == "SUSPENDED"
		if connected {
			lost = time.Time{}
			if token == "" {
				token = strconv.FormatUint(uint64(time.Now().UnixNano()), 10)
				publish("attachment", token)
			}
			if mode == "debug" && stop == nil {
				var ctx context.Context
				ctx, stop = context.WithCancel(context.Background())
				done = make(chan struct{})
				go runDebug(ctx, &trusted, done)
			}
		} else if mode != "charge" && token != "" {
			if stop != nil {
				stop()
				<-done
				stop = nil
			}
			if lost.IsZero() {
				lost = time.Now()
			}
			if time.Since(lost) > 3*time.Second {
				os.Remove(usbRun + "attachment")
				token = ""
				if mode != "standard" {
					restore()
				}
			}
		}
		if mode != "charge" && (state == "unavailable" || field(android+"enable") != "1") {
			restore()
			continue
		}
		request := usbRun + "mode-request"
		b, err := os.ReadFile(request)
		if err != nil {
			continue
		}
		if os.Remove(request) != nil {
			continue
		}
		next, err := usbRequest(token, string(b))
		if err == nil && !connected && !(mode == "charge" && next == "standard") {
			err = errors.New("Reconnect USB first")
		}
		if err == nil && mode != next {
			if err = switchMode(next); err != nil {
				fmt.Fprintln(os.Stderr, err)
				restore()
			}
		}
		if err != nil {
			publish("mode-error", err.Error())
		} else {
			publish("mode-error", "")
		}
	}
}
