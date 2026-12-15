// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package main

import (
	"crypto/sha256"
	"fmt"
	"slices"
	"strings"
	"unicode"
	"unicode/utf8"
)

// Only display metadata enters the picker. Keep site-provided text on a
// single panel command and out of the credential matching decision.
type account struct{ site, label string }

func accountName(values ...string) string {
	for _, value := range values {
		value = strings.Join(strings.FieldsFunc(value, func(r rune) bool {
			return !unicode.IsPrint(r) || unicode.IsSpace(r)
		}), " ")
		if len(value) > 64 {
			end := 61
			for !utf8.RuneStart(value[end]) {
				end--
			}
			value = value[:end] + "..."
		}
		if value != "" {
			return value
		}
	}
	return ""
}

func (c *credential) label() string {
	name := accountName(c.Name, "Saved account")
	// A stable suffix also distinguishes unnamed or identically named keys.
	id := sha256.Sum256(c.ID)
	return fmt.Sprintf("%s [%x]", name, id[:4])
}

// The panel owns the sole outstanding PIN prompt. Local management starts
// only from the idle screen and closes before answering any USB request.
type management struct{ vault *unlocked }

func (m *management) close() {
	if m.vault != nil {
		m.vault.clearSecrets()
		m.vault = nil
	}
}

func (m *management) open(s store, pin []byte) ([]account, error) {
	defer clear(pin)
	m.close()
	u, err := s.unlock(pin)
	if err != nil {
		return nil, err
	}
	if len(u.Keys) == 0 {
		u.clearSecrets()
		return nil, nil
	}
	m.vault = u
	var entries []account
	for i := len(u.Keys) - 1; i >= 0; i-- {
		c := &u.Keys[i]
		if !validRP(c.RP) {
			m.close()
			return nil, storage
		}
		entries = append(entries, account{c.RP, c.label()})
	}
	return entries, nil
}

// Only a fresh, local confirmation may remove one key from this snapshot.
// There is no host command to list or remove credentials.
func (m *management) remove(s store, index int, selected account) error {
	defer m.close()
	u := m.vault
	if u == nil || index < 0 || index >= len(u.Keys) {
		return denied
	}
	i := len(u.Keys) - 1 - index
	c := &u.Keys[i]
	if c.RP != selected.site || c.label() != selected.label {
		return denied
	}
	clear(c.Private)
	clear(c.Secret)
	u.Keys = slices.Delete(u.Keys, i, i+1)
	return u.save(s, false)
}
