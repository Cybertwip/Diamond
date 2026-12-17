// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
//go:build linux && arm

package main

import (
	"diamond/sdcheck"

	"context"
	"errors"
	"fmt"
	"os"
	"os/exec"
	"strings"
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

func runDebug(ctx context.Context, done chan struct{}) {
	defer close(done)
	for ctx.Err() == nil {
		tty, err := openSerial()
		if os.IsNotExist(err) {
			// The stock kernel can create ttyGS0 only after configuration.
			exec.CommandContext(ctx, "/bin/mdev", "-s").Run()
		}
		if err == nil {
			stop := context.AfterFunc(ctx, func() { tty.Close() })
			serveDebug(ctx, tty)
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

// Always keep the controller loaded. Only a selected function may claim it.
func loadUSBModule(module string) error {
	if _, err := os.Stat("/sys/module/" + module); err == nil {
		return nil
	}
	ctx, cancel := context.WithTimeout(context.Background(), 4*time.Second)
	defer cancel()
	output, err := exec.CommandContext(ctx, "/bin/insmod", "/misc/modules/"+module+".ko").CombinedOutput()
	if err != nil {
		fmt.Fprintf(os.Stderr, "insmod %s: %v %s\n", module, err, output)
		if ctx.Err() != nil {
			return fmt.Errorf("%s timed out", module)
		}
		message := strings.TrimSpace(string(output))
		if i := strings.LastIndex(message, ": "); i >= 0 {
			message = message[i+2:]
		}
		if message == "" || len(message) > 80 {
			message = err.Error()
		}
		return fmt.Errorf("%s: %s", module, message)
	}
	return nil
}

func releaseUSBFunction(module string) error {
	if _, err := os.Stat("/sys/module/" + module); os.IsNotExist(err) {
		return nil
	}
	name, err := syscall.BytePtrFromString(module)
	if err != nil {
		return err
	}
	if _, _, result := syscall.Syscall(syscall.SYS_DELETE_MODULE, uintptr(unsafe.Pointer(name)), syscall.O_NONBLOCK, 0); result != 0 {
		return fmt.Errorf("release %s: %w", module, result)
	}
	time.Sleep(250 * time.Millisecond)
	return nil
}

func startUSBFunction(module, expected string) error {
	if err := loadUSBModule("udc"); err != nil {
		return err
	}
	if err := loadUSBModule(module); err != nil {
		return err
	}
	for attempt := 0; attempt < 20; attempt++ {
		if _, err := os.Stat(expected); err == nil {
			return nil
		}
		time.Sleep(50 * time.Millisecond)
	}
	return fmt.Errorf("%s failed to initialize", module)
}

func switchHID(profile string, on bool) error {
	module := "j13_fido"
	if profile == "hid" {
		module = "j13_pad"
	} else if profile != "vault" {
		return errors.New("invalid HID profile")
	}
	if !on {
		return releaseUSBFunction(module)
	}
	if err := releaseUSBFunction("g_android"); err != nil {
		return err
	}
	return startUSBFunction(module, "/sys/kernel/"+module+"/session")
}

func watchUSB() error {
	if !isGS702C(os.DirFS("/")) {
		return errors.New("unverified J13 USB board")
	}
	var stop context.CancelFunc
	var done chan struct{}
	s := usbSession{run: usbRun, g: &gadget{root: android}, debug: func(on bool) error {
		if done != nil {
			select {
			case <-done:
				stop, done = nil, nil
			default:
			}
		}
		if on && stop == nil {
			var ctx context.Context
			ctx, stop = context.WithCancel(context.Background())
			done = make(chan struct{})
			go runDebug(ctx, done)
		} else if !on && stop != nil {
			stop()
			select {
			case <-done:
				stop, done = nil, nil
			case <-time.After(time.Second):
				return errors.New("USB debug port is still closing")
			}
		}
		return nil
	}}
	library := sdLibrary{
		detect: func() sdCard { return externalSD("/sys", "/proc/self/mountinfo", blockDevice) },
		tools:  "/opt/diamond/bin/sd", root: "/storage/.diamond-card", run: "/run/diamond-sd-",
	}
	library.unavailable(nil)
	for _, key := range []string{"offer", "initialize", "formatting"} {
		os.Remove(library.run + key)
	}
	s.g.probe = library.probe
	s.g.publicLock = sdcheck.PublicLock
	s.g.share = sdcheck.ExclusivePublicShare(s.g.publicLock, library.share)
	s.closeProfiles = library.closeProfiles
	s.usbPower = func() string { return field("/sys/class/power_supply/atc260x-usb/online") }
	s.stock = func() error { return startUSBFunction("g_android", android+"enable") }
	if _, err := os.Stat("/misc/modules/j13_fido.ko"); err == nil &&
		field("/proc/version") == field("/etc/j13-version") && inJ13Initramfs(os.DirFS("/")) {
		s.hid = switchHID
		s.publish("vault-available", "enabled")
		if _, err := os.Stat("/misc/modules/j13_pad.ko"); err == nil {
			s.publish("pad-available", "enabled")
		}
	}
	for {
		now := time.Now()
		s.tick(now)
		if _, err := os.Stat(usbRun + "shutdown"); os.IsNotExist(err) {
			if s.mode != "pc" && s.mode != "hid" && s.mode != "vault" {
				library.initialize()
			}
			library.profileTick()
		}
		if s.mode == "hid" {
			// The dashboard publishes a fresh atomic sample every 16 ms.
			// The transport must release buttons if the dashboard stops.
			if err := sendGamepad(time.Now()); err != nil {
				s.passive(time.Now(), "Gamepad stopped: "+err.Error())
			}
			time.Sleep(16 * time.Millisecond)
		} else {
			time.Sleep(200 * time.Millisecond)
		}
	}
}

func sendGamepad(now time.Time) error {
	const root = "/sys/kernel/j13_pad/"
	id, err := os.ReadFile(root + "session")
	if err != nil {
		return err
	}
	if len(id) != 4 {
		return errors.New("bad USB session")
	}
	var buf [18]byte
	if string(id) == "\x00\x00\x00\x00" {
		return nil
	}
	copy(buf[:4], id)
	if f, e := os.OpenFile(usbRun+"touch-pad", os.O_RDONLY|syscall.O_NOFOLLOW|syscall.O_NONBLOCK, 0); e == nil {
		info, e := f.Stat()
		if e == nil && info.Mode().IsRegular() && info.Size() == 14 && info.Mode().Perm()&0022 == 0 && info.Sys().(*syscall.Stat_t).Uid == 0 {
			var input [14]byte
			if n, e := f.Read(input[:]); e == nil && n == len(input) {
				sample := gamepadSample(input, now.Sub(info.ModTime()))
				copy(buf[4:], sample[:])
			}
		}
		f.Close()
	}
	out, err := os.OpenFile(root+"packet", os.O_WRONLY|syscall.O_NOFOLLOW, 0)
	if err != nil {
		return err
	}
	defer out.Close()
	n, err := out.Write(buf[:])
	if errors.Is(err, syscall.EAGAIN) || errors.Is(err, syscall.ENODEV) {
		return nil
	}
	if err == nil && n != len(buf) {
		return errors.New("incomplete gamepad transfer")
	}
	return err
}
