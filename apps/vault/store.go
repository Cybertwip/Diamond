// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
// Diamond Vault. Only the local dashboard supplies a PIN. No secret or
// decrypted credential record is written to the gadget or command line.
package main

import (
	"crypto/aes"
	"crypto/cipher"
	"crypto/hmac"
	"crypto/pbkdf2"
	"crypto/rand"
	"crypto/sha1" // Only the legacy HMAC challenge-response primitive.
	"crypto/sha256"
	"errors"
	"io"
	"os"
	"path/filepath"
	"time"
)

var denied = errors.New("vault locked")
var storage = errors.New("vault storage unavailable")

const version = "DiamondVault1"
const maxKeys = 64

type credential struct {
	ID, User, Private, Secret []byte
	RP                        string
	Resident                  bool
	Name                      string `cbor:"Name,omitempty"`
}
type records struct {
	Keys   []credential
	Legacy []byte
}
type store struct{ dir string }
type strikes struct {
	Attempts int
	Until    int64
}

func random(n int) []byte { v := make([]byte, n); rand.Read(v); return v }
func validPIN(p []byte) bool {
	if len(p) < 6 || len(p) > 12 {
		return false
	}
	for _, c := range p {
		if c < '0' || c > '9' {
			return false
		}
	}
	return true
}

func (s store) read(name string) ([]byte, error) {
	path := filepath.Join(s.dir, name)
	fi, e := os.Lstat(path)
	if e != nil {
		return nil, e
	}
	if !fi.Mode().IsRegular() || fi.Mode().Perm()&0077 != 0 || fi.Size() > 131072 {
		return nil, storage
	}
	return os.ReadFile(path)
}

func (s store) write(name string, data []byte, create bool) error {
	f, e := os.CreateTemp(s.dir, ".pending-")
	if e != nil {
		return e
	}
	defer os.Remove(f.Name())
	if _, e = f.Write(data); e == nil {
		e = f.Sync()
	}
	if err := f.Close(); e == nil {
		e = err
	}
	if e != nil {
		return e
	}
	target := filepath.Join(s.dir, name)
	if create {
		e = os.Link(f.Name(), target)
	} else {
		e = os.Rename(f.Name(), target)
	}
	if e != nil {
		return e
	}
	d, e := os.Open(s.dir)
	if e != nil {
		return e
	}
	defer d.Close()
	return d.Sync()
}

func derive(pin, salt []byte) (cipher.AEAD, error) {
	key, e := pbkdf2.Key(sha256.New, string(pin), salt, 600000, 32)
	if e != nil {
		return nil, e
	}
	defer clear(key)
	block, e := aes.NewCipher(key)
	if e != nil {
		return nil, e
	}
	return cipher.NewGCM(block)
}

type unlocked struct {
	records
	aead cipher.AEAD
	salt []byte
}

// Minimize lifetime of decrypted records. Go and its crypto providers can
// keep other copies, so this is not a secure-element isolation boundary.
func (u *unlocked) clearSecrets() {
	clear(u.Legacy)
	for i := range u.Keys {
		clear(u.Keys[i].Private)
		clear(u.Keys[i].Secret)
	}
	u.aead = nil
}

func (u *unlocked) save(s store, first bool) error {
	plain, e := encode.Marshal(u.records)
	if e != nil {
		return e
	}
	defer clear(plain)
	nonce := random(u.aead.NonceSize())
	header := append(append([]byte(version), u.salt...), nonce...)
	return s.write("vault.bin", u.aead.Seal(header, nonce, plain, []byte(version)), first)
}

func (s store) setup(pin []byte) error {
	if !validPIN(pin) {
		return denied
	}
	salt := random(16)
	a, e := derive(pin, salt)
	if e != nil {
		return e
	}
	u := unlocked{records{Legacy: random(20)}, a, salt}
	defer u.clearSecrets()
	return u.save(s, true)
}

func (s store) unlock(pin []byte) (*unlocked, error) {
	if !validPIN(pin) {
		return nil, denied
	}
	var fail strikes
	if b, e := s.read("attempts"); e == nil {
		if decode.Unmarshal(b, &fail) != nil || fail.Attempts < 0 || fail.Attempts > 20 {
			return nil, denied
		}
	} else if !os.IsNotExist(e) {
		return nil, storage
	}
	if time.Now().Unix() < fail.Until {
		return nil, denied
	}
	raw, e := s.read("vault.bin")
	if e != nil || len(raw) < len(version)+16+12+16 || string(raw[:len(version)]) != version {
		return nil, storage
	}
	salt := raw[len(version) : len(version)+16]
	a, e := derive(pin, salt)
	if e != nil {
		return nil, storage
	}
	data := raw[len(version)+16:]
	plain, e := a.Open(nil, data[:a.NonceSize()], data[a.NonceSize():], []byte(version))
	if e != nil {
		fail.Attempts = min(20, fail.Attempts+1)
		fail.Until = time.Now().Unix() + (1 << min(fail.Attempts, 9))
		b, _ := encode.Marshal(fail)
		if s.write("attempts", b, false) != nil {
			return nil, storage
		}
		return nil, denied
	}
	defer clear(plain)
	u := &unlocked{aead: a, salt: salt}
	if decode.Unmarshal(plain, &u.records) != nil || len(u.Keys) > maxKeys || len(u.Legacy) != 20 {
		return nil, storage
	}
	if fail.Attempts > 0 && s.write("attempts", []byte{0xa0}, false) != nil {
		return nil, storage
	}
	return u, nil
}

// Yubico OTP HMAC-SHA1 uses a distinct 20-byte key and raw challenge, not
// the credential-specific HMAC-SHA256 secret negotiated through CTAP2.
func legacyMAC(key, challenge []byte) ([]byte, error) {
	if len(key) != 20 || len(challenge) > 64 {
		return nil, denied
	}
	mac := hmac.New(sha1.New, key)
	if _, e := mac.Write(challenge); e != nil {
		return nil, io.ErrShortWrite
	}
	return mac.Sum(nil), nil
}
