// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package main

import (
	"bytes"
	"context"
	"crypto/ecdh"
	"crypto/ecdsa"
	"crypto/elliptic"
	"crypto/rand"
	"crypto/sha256"
	"github.com/fxamacker/cbor/v2"
	"strings"
)

var decode, encode = modes()

func modes() (cbor.DecMode, cbor.EncMode) {
	d, e := (cbor.DecOptions{DupMapKey: cbor.DupMapKeyEnforcedAPF, MaxNestedLevels: 8, MaxArrayElements: 64, MaxMapPairs: 32, IndefLength: cbor.IndefLengthForbidden, TagsMd: cbor.TagsForbidden}).DecMode()
	if e != nil {
		panic(e)
	}
	m, e := cbor.CTAP2EncOptions().EncMode()
	if e != nil {
		panic(e)
	}
	return d, m
}

type fields = map[int]any
type attrs = map[string]any
type desc struct {
	Type string `cbor:"type"`
	ID   []byte `cbor:"id"`
}
type params struct {
	Type string `cbor:"type"`
	Alg  int    `cbor:"alg"`
}
type extensions = map[string]cbor.RawMessage
type makeRequest struct {
	Hash []byte `cbor:"1,keyasint"`
	RP   struct {
		ID string `cbor:"id"`
	} `cbor:"2,keyasint"`
	User struct {
		ID          []byte `cbor:"id"`
		Name        string `cbor:"name"`
		DisplayName string `cbor:"displayName"`
	} `cbor:"3,keyasint"`
	Algorithms []params        `cbor:"4,keyasint"`
	Exclude    []desc          `cbor:"5,keyasint"`
	Ext        extensions      `cbor:"6,keyasint"`
	Options    map[string]bool `cbor:"7,keyasint"`
	Auth       cbor.RawMessage `cbor:"8,keyasint"`
}
type getRequest struct {
	RP      string          `cbor:"1,keyasint"`
	Hash    []byte          `cbor:"2,keyasint"`
	Allow   []desc          `cbor:"3,keyasint"`
	Ext     extensions      `cbor:"4,keyasint"`
	Options map[string]bool `cbor:"5,keyasint"`
	Auth    cbor.RawMessage `cbor:"6,keyasint"`
}
type authenticator struct {
	context   context.Context
	store     store
	agreement *ecdh.PrivateKey
	confirm   func(action, rp string) ([]byte, bool)
	choose    func(rp string, names []string) (int, bool)
}

func newAuth(s store, confirm func(string, string) ([]byte, bool)) *authenticator {
	k, e := ecdh.P256().GenerateKey(rand.Reader)
	if e != nil {
		panic(e)
	}
	return &authenticator{context: context.Background(), store: s, agreement: k, confirm: confirm}
}
func (a *authenticator) authorize(action, rp string) (*unlocked, byte) {
	pin, ok := a.confirm(action, rp)
	defer clear(pin)
	if !ok {
		return nil, 0x27
	}
	vault, e := a.store.unlock(pin)
	if e != nil {
		return nil, 0x27
	}
	if a.context.Err() != nil {
		vault.clearSecrets()
		return nil, 0x2d
	}
	return vault, 0
}
func validRP(rp string) bool {
	if len(rp) == 0 || len(rp) > 253 {
		return false
	}
	for _, label := range strings.Split(rp, ".") {
		if len(label) == 0 || len(label) > 63 || label[0] == '-' || label[len(label)-1] == '-' {
			return false
		}
		for _, c := range label {
			if !(c >= 'a' && c <= 'z' || c >= '0' && c <= '9' || c == '-') {
				return false
			}
		}
	}
	return true
}
func includes(list []desc, id []byte) bool {
	for _, d := range list {
		if d.Type == "public-key" && bytes.Equal(id, d.ID) {
			return true
		}
	}
	return false
}
func authenticatorData(rp string, attested []byte, ext attrs) ([]byte, error) {
	hash := sha256.Sum256([]byte(rp))
	// A zero counter is used consistently. Do not advertise a rollback-proof
	// signature counter on reversible eMMC storage.
	data := append(hash[:], 0x05, 0, 0, 0, 0)
	if attested != nil {
		data[32] |= 0x40
		data = append(data, attested...)
	}
	if len(ext) > 0 {
		raw, err := encode.Marshal(ext)
		if err != nil {
			return nil, err
		}
		data[32] |= 0x80
		data = append(data, raw...)
	}
	return data, nil
}
func (a *authenticator) make(raw []byte) (fields, byte) {
	var q makeRequest
	if decode.Unmarshal(raw, &q) != nil {
		return nil, 0x12
	}
	if len(q.Hash) != 32 || !validRP(q.RP.ID) || len(q.User.ID) == 0 || len(q.User.ID) > 64 {
		return nil, 0x02
	}
	if q.Auth != nil {
		return nil, 0x33
	}
	if _, ok := q.Options["up"]; ok {
		return nil, 0x2c
	}
	supported := false
	for _, alg := range q.Algorithms {
		if alg.Type == "public-key" && alg.Alg == -7 {
			supported = true
		}
	}
	if !supported {
		return nil, 0x26
	}
	ext := attrs{}
	if v, ok := q.Ext["hmac-secret"]; ok {
		var enabled bool
		if decode.Unmarshal(v, &enabled) != nil || !enabled {
			return nil, 0x02
		}
		ext["hmac-secret"] = true
	}
	vault, status := a.authorize("CREATE", q.RP.ID)
	if status != 0 {
		return nil, status
	}
	defer vault.clearSecrets()
	for _, cred := range vault.Keys {
		if cred.RP != q.RP.ID {
			continue
		}
		if includes(q.Exclude, cred.ID) {
			return nil, 0x19
		}
		// A site may have several accounts. Protect an existing passkey for
		// the same opaque user handle from silent replacement.
		if q.Options["rk"] && cred.Resident && bytes.Equal(cred.User, q.User.ID) {
			return nil, 0x19
		}
	}
	if len(vault.Keys) >= maxKeys {
		return nil, 0x28
	}
	private, e := ecdsa.GenerateKey(elliptic.P256(), rand.Reader)
	if e != nil {
		return nil, 0x7f
	}
	scalar, e := private.Bytes()
	if e != nil {
		return nil, 0x7f
	}
	key := credential{ID: random(32), RP: q.RP.ID, User: q.User.ID, Private: scalar, Resident: q.Options["rk"]}
	key.Name = accountName(q.User.Name, q.User.DisplayName)
	if len(ext) > 0 {
		key.Secret = random(32)
	}
	public, e := private.PublicKey.Bytes()
	if e != nil {
		return nil, 0x7f
	}
	coseKey, e := encode.Marshal(pubKey(public, -7))
	if e != nil {
		return nil, 0x7f
	}
	attested := append(make([]byte, 16), 0, 32)
	attested = append(append(attested, key.ID...), coseKey...)
	data, e := authenticatorData(key.RP, attested, ext)
	if e != nil {
		return nil, 0x7f
	}
	vault.Keys = append(vault.Keys, key)
	if a.context.Err() != nil {
		return nil, 0x2d
	}
	if vault.save(a.store, false) != nil {
		return nil, 0x7f
	}
	return fields{1: "none", 2: data, 3: attrs{}}, 0
}
func (a *authenticator) get(raw []byte) (fields, byte) {
	var q getRequest
	if decode.Unmarshal(raw, &q) != nil {
		return nil, 0x12
	}
	if len(q.Hash) != 32 || !validRP(q.RP) {
		return nil, 0x02
	}
	if q.Auth != nil {
		return nil, 0x33
	}
	if up, set := q.Options["up"]; set && !up {
		return nil, 0x2b
	}
	vault, status := a.authorize("SIGN", q.RP)
	if status != 0 {
		return nil, status
	}
	defer vault.clearSecrets()
	// Vault appends registrations. Offer discoverable accounts newest first.
	var matches []*credential
	for i := len(vault.Keys) - 1; i >= 0; i-- {
		key := &vault.Keys[i]
		if key.RP != q.RP || (q.Allow == nil && !key.Resident) || (q.Allow != nil && !includes(q.Allow, key.ID)) {
			continue
		}
		matches = append(matches, key)
		if q.Allow != nil {
			break
		}
	}
	if len(matches) == 0 {
		return nil, 0x2e
	}
	key := matches[0]
	if len(matches) > 1 {
		if a.choose == nil {
			return nil, 0x27
		}
		names := make([]string, len(matches))
		for i, match := range matches {
			names[i] = match.label()
		}
		i, ok := a.choose(q.RP, names)
		if !ok || i < 0 || i >= len(matches) {
			return nil, 0x27
		}
		key = matches[i]
	}
	if a.context.Err() != nil {
		return nil, 0x2d
	}
	ext := attrs{}
	if v, ok := q.Ext["hmac-secret"]; ok && len(key.Secret) > 0 {
		secret, code := hmacSecret(a.agreement, key.Secret, v)
		if code != 0 {
			return nil, code
		}
		ext["hmac-secret"] = secret
	}
	data, e := authenticatorData(q.RP, nil, ext)
	if e != nil {
		return nil, 0x7f
	}
	private, e := ecdsa.ParseRawPrivateKey(elliptic.P256(), key.Private)
	if e != nil {
		return nil, 0x7f
	}
	digest := sha256.Sum256(append(data, q.Hash...))
	sig, e := ecdsa.SignASN1(rand.Reader, private, digest[:])
	if e != nil {
		return nil, 0x7f
	}
	out := fields{1: desc{"public-key", key.ID}, 2: data, 3: sig}
	if key.Resident {
		out[4] = attrs{"id": key.User}
	}
	if len(matches) > 1 {
		out[6] = true
	}
	return out, 0
}
func (a *authenticator) ctap(b []byte) []byte {
	if len(b) == 0 || len(b) > 4096 {
		return []byte{3}
	}
	var out fields
	var status byte
	switch b[0] {
	case 1:
		out, status = a.make(b[1:])
	case 2:
		out, status = a.get(b[1:])
	case 4:
		if len(b) != 1 {
			return []byte{3}
		}
		out = fields{1: []string{"FIDO_2_0"}, 2: []string{"hmac-secret"}, 3: make([]byte, 16), 4: attrs{"rk": true, "up": true, "uv": true, "plat": false}, 5: 4096, 6: []int{1}}
	case 6:
		var p struct {
			Protocol int `cbor:"1,keyasint"`
			Command  int `cbor:"2,keyasint"`
		}
		if decode.Unmarshal(b[1:], &p) != nil || p.Protocol != 1 || p.Command != 2 {
			return []byte{0x02}
		}
		out = fields{1: pubKey(a.agreement.PublicKey().Bytes(), -25)}
	default:
		return []byte{1}
	}
	if status != 0 {
		return []byte{status}
	}
	raw, e := encode.Marshal(out)
	if e != nil {
		return []byte{0x7f}
	}
	return append([]byte{0}, raw...)
}
