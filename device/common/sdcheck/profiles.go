// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package sdcheck

// ProfileLease tracks a published grant separately from a writable mount.
// A mount may remain busy after its last app exits, or be owned by PC Mode.
// The storage worker calls Tick serially while polling the shared app lock.
type ProfileLease struct {
	granted, invalidated bool
}

func (p *ProfileLease) Held() bool { return p.granted || p.invalidated }

func (p *ProfileLease) Release(revoke func(), closeMount func() error) error {
	revoke()
	// A busy unmount must never leave a phantom grant. The next request
	// must verify the mount again, even when no remount was necessary.
	*p = ProfileLease{}
	return closeMount()
}

func (p *ProfileLease) Tick(requested, needsClose bool, valid func() bool,
	acquire func() bool, revoke func(), closeMount func() error) error {
	if !requested {
		if p.Held() || needsClose {
			return p.Release(revoke, closeMount)
		}
		return nil
	}
	if p.granted && !valid() {
		revoke()
		// Never substitute a different card while existing clients hold
		// their lease. Wait for all of them to disconnect.
		p.granted, p.invalidated = false, true
	}
	if !p.Held() {
		p.granted = acquire()
	}
	return nil
}
