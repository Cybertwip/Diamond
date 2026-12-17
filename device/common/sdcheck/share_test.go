// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package sdcheck

import (
	"os"
	"path/filepath"
	"syscall"
	"testing"
	"time"
)

func TestPublicShareRequestsHandoffBeforeDisconnect(t *testing.T) {
	path := filepath.Join(t.TempDir(), "public-lock")
	writer, err := os.Create(path)
	if err != nil {
		t.Fatal(err)
	}
	defer writer.Close()
	if err = syscall.Flock(int(writer.Fd()), syscall.LOCK_EX); err != nil {
		t.Fatal(err)
	}
	if hold, err := RequestPublicShare(path, 0); err == nil || hold != nil {
		t.Fatal("a busy installer allowed USB to take the disk")
	}
	observer, err := os.OpenFile(path+".request", os.O_RDWR, 0)
	if err != nil {
		t.Fatal(err)
	}
	defer observer.Close()
	if err := syscall.Flock(int(observer.Fd()), syscall.LOCK_SH|syscall.LOCK_NB); err != nil {
		t.Fatal("timeout left a stale request", err)
	}
	syscall.Flock(int(observer.Fd()), syscall.LOCK_UN)
	done := make(chan error, 1)
	go func() {
		deadline := time.Now().Add(time.Second)
		for time.Now().Before(deadline) {
			if syscall.Flock(int(observer.Fd()), syscall.LOCK_SH|syscall.LOCK_NB) == syscall.EWOULDBLOCK {
				done <- syscall.Flock(int(writer.Fd()), syscall.LOCK_UN)
				return
			}
			syscall.Flock(int(observer.Fd()), syscall.LOCK_UN)
			time.Sleep(time.Millisecond)
		}
		done <- os.ErrDeadlineExceeded
	}()
	hold, err := RequestPublicShare(path, 2*time.Second)
	if waitErr := <-done; err != nil || waitErr != nil {
		t.Fatal(err, waitErr)
	}
	defer hold.Close()
	if syscall.Flock(int(observer.Fd()), syscall.LOCK_SH|syscall.LOCK_NB) != syscall.EWOULDBLOCK {
		t.Fatal("Windows could reacquire FAT before the USB worker bound it")
	}
}
