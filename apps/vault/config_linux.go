// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package main

import (
	"context"
	"os"
	"syscall"
	"unsafe"
)

func ensureConfigFS() error {
	const path = "/sys/kernel/config"
	if _, e := os.Stat(path + "/usb_gadget"); e == nil {
		return nil
	}
	return syscall.Mount("configfs", path, "configfs", syscall.MS_NOSUID|syscall.MS_NOEXEC|syscall.MS_NODEV, "")
}

// HID feature transfers use control endpoint zero on Linux 6.12+. f_hid
// signals POLLPRI for GET_REPORT. The response is one-shot, never cached.
func featureQueue(ctx context.Context) <-chan featureEvent {
	events := make(chan featureEvent)
	go func() {
		f, err := os.OpenFile("/dev/hidg1", os.O_RDWR|syscall.O_NONBLOCK|syscall.O_NOFOLLOW, 0)
		if err != nil {
			return
		}
		defer f.Close()
		fd := f.Fd()
		// os.File.Fd may put the descriptor back in blocking mode.
		if syscall.SetNonblock(int(fd), true) != nil {
			return
		}
		for ctx.Err() == nil {
			poll := struct {
				FD            int32
				Events, Ready int16
			}{int32(fd), 3, 0}
			wait := syscall.NsecToTimespec(100000000)
			_, _, e := syscall.Syscall6(syscall.SYS_PPOLL, uintptr(unsafe.Pointer(&poll)), 1, uintptr(unsafe.Pointer(&wait)), 0, 0, 0)
			if e == syscall.EINTR {
				continue
			}
			if e != 0 || poll.Ready&0x38 != 0 {
				return
			}
			if poll.Ready&1 != 0 {
				var p feature
				n, err := syscall.Read(int(fd), p[:])
				if err == nil && n == 8 {
					select {
					case events <- featureEvent{packet: p}:
					case <-ctx.Done():
						return
					}
				}
			}
			if poll.Ready&2 != 0 {
				var id byte
				if _, _, err := syscall.Syscall(syscall.SYS_IOCTL, fd, 0x80016741, uintptr(unsafe.Pointer(&id))); err != 0 {
					return
				}
				if id != 0 {
					return
				}
				reply := make(chan feature, 1)
				select {
				case events <- featureEvent{reply: reply}:
				case <-ctx.Done():
					return
				}
				var arg [72]byte
				arg[1] = 1
				arg[2] = 8
				select {
				case r := <-reply:
					copy(arg[4:], r[:])
				case <-ctx.Done():
					return
				}
				if _, _, err := syscall.Syscall(syscall.SYS_IOCTL, fd, 0x40486742, uintptr(unsafe.Pointer(&arg[0]))); err != 0 {
					return
				}
			}
		}
	}()
	return events
}
