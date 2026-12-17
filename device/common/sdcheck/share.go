// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package sdcheck

import (
	"errors"
	"os"
	"syscall"
	"time"
)

const PublicLock = "/run/diamond-sd-public-lock"

// Tell the app namespace to flush its FAT mount before disconnecting
// the current USB function. The request lasts until the gadget has its
// own writer lock. Crashes release both locks without leaving state.
func RequestPublicShare(path string, timeout time.Duration) (*os.File, error) {
	request, err := os.OpenFile(path+".request", os.O_CREATE|os.O_RDWR|syscall.O_NOFOLLOW, 0600)
	if err != nil {
		return nil, err
	}
	if err := syscall.Flock(int(request.Fd()), syscall.LOCK_EX|syscall.LOCK_NB); err != nil {
		request.Close()
		return nil, err
	}
	writer, err := os.OpenFile(path, os.O_CREATE|os.O_RDWR|syscall.O_NOFOLLOW, 0600)
	if err != nil {
		request.Close()
		return nil, err
	}
	defer writer.Close()
	deadline := time.Now().Add(timeout)
	for {
		err = syscall.Flock(int(writer.Fd()), syscall.LOCK_EX|syscall.LOCK_NB)
		if err == nil {
			return request, nil
		}
		if !errors.Is(err, syscall.EWOULDBLOCK) || !time.Now().Before(deadline) {
			request.Close()
			if errors.Is(err, syscall.EWOULDBLOCK) {
				return nil, errors.New("SD card is still saving files")
			}
			return nil, err
		}
		time.Sleep(50 * time.Millisecond)
	}
}

// A writable FAT mount in the Windows namespace and a USB block export
// must never overlap. Keep the lock through LUN removal and any retry.
func ExclusivePublicShare[T any](path string, share func(T, bool) error) func(T, bool) error {
	var writer *os.File
	return func(image T, on bool) error {
		if !on {
			if err := share(image, false); err != nil {
				return err
			}
			if writer != nil {
				writer.Close()
				writer = nil
			}
			return nil
		}
		if writer != nil {
			return errors.New("SD card already shared")
		}
		f, err := os.OpenFile(path, os.O_CREATE|os.O_RDWR|syscall.O_NOFOLLOW, 0600)
		if err != nil {
			return err
		}
		if err := syscall.Flock(int(f.Fd()), syscall.LOCK_EX|syscall.LOCK_NB); err != nil {
			f.Close()
			if errors.Is(err, syscall.EWOULDBLOCK) {
				return errors.New("SD card is still saving files")
			}
			return err
		}
		if err := share(image, true); err != nil {
			f.Close()
			return err
		}
		writer = f
		return nil
	}
}
