// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package sdcheck

import (
	"syscall"
	"testing"
)

func TestProfileReopenAfterCrashAndBusyUnmount(t *testing.T) {
	var p ProfileLease
	var published bool
	var grants, closes int
	tick := func(request, writing bool) error {
		return p.Tick(request, writing, func() bool { return true },
			func() bool { grants++; published = true; return true },
			func() { published = false }, func() error {
				closes++
				if closes == 1 {
					return syscall.EBUSY
				}
				return nil
			})
	}
	if tick(true, false) != nil || tick(true, true) != nil || grants != 1 || !published {
		t.Fatal("overlapping apps did not share one grant")
	}
	if tick(false, true) != syscall.EBUSY || published || p.Held() {
		t.Fatal("swipe-close left a phantom grant after a busy unmount")
	}
	if tick(true, true) != nil || !published || grants != 2 {
		t.Fatal("a new launcher could not acquire the still-mounted profile")
	}
	if tick(false, true) != nil || p.Held() || published || closes != 2 {
		t.Fatal("final unmount did not complete")
	}
}

func TestProfilePublicationAndCardChange(t *testing.T) {
	var p ProfileLease
	var grants, releases int
	tick := func(request, valid bool) {
		t.Helper()
		err := p.Tick(request, false, func() bool { return valid },
			func() bool { grants++; return grants > 1 },
			func() { releases++ }, func() error { return nil })
		if err != nil {
			t.Fatal(err)
		}
	}
	tick(true, true)
	if p.Held() {
		t.Fatal("publication failure pinned a nonexistent grant")
	}
	tick(true, true)
	tick(true, false)
	tick(true, true)
	if grants != 2 || releases != 1 {
		t.Fatal("replaced a card under an active app")
	}
	tick(false, false)
	tick(true, true)
	if grants != 3 || !p.Held() {
		t.Fatal("new card unavailable after all clients exited")
	}
}
