// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package main

import (
	"bytes"
	"crypto/aes"
	"crypto/cipher"
	"crypto/ecdh"
	"crypto/ecdsa"
	"crypto/elliptic"
	"crypto/rand"
	"crypto/sha256"
	"crypto/x509"
	"encoding/binary"
	"encoding/hex"
	"encoding/json"
	"github.com/fxamacker/cbor/v2"
	"os"
	"path/filepath"
	"testing"
	"time"
)

const testPIN = "120689"

func check(t *testing.T, e error) {
	t.Helper()
	if e != nil {
		t.Fatal(e)
	}
}
func marshal(t *testing.T, v any) []byte {
	t.Helper()
	b, e := encode.Marshal(v)
	check(t, e)
	return b
}
func fixture(t *testing.T) *transport {
	t.Helper()
	s := store{t.TempDir()}
	check(t, s.setup([]byte(testPIN)))
	v := &transport{auth: newAuth(s, func(action, rp string) ([]byte, bool) { return []byte(testPIN), true })}
	nonce := random(8)
	m := exchange(t, v, message{broadcast, initHID, nonce})
	if m.cmd != initHID || len(m.data) != 17 || !bytes.Equal(m.data[:8], nonce) || binary.BigEndian.Uint32(m.data[8:]) != v.cid || m.data[16] != 12 {
		t.Fatal("INIT response")
	}
	return v
}
func exchange(t *testing.T, v *transport, m message) message {
	t.Helper()
	var parsed message
	for _, r := range m.reports() {
		parsed = v.receive(r, time.Now())
	}
	if parsed.cmd == 0 {
		t.Fatal("incomplete message")
	}
	reply := v.invoke(parsed)
	var reassembled assembly
	for _, r := range reply.reports() {
		parsed = reassembled.accept(r, time.Now())
	}
	return parsed
}
func cmd(t *testing.T, v *transport, code byte, in fields, status byte) map[int]cbor.RawMessage {
	t.Helper()
	data := []byte{code}
	if in != nil {
		data = append(data, marshal(t, in)...)
	}
	reply := exchange(t, v, message{v.cid, cborHID, data})
	if reply.cmd != cborHID || len(reply.data) == 0 || reply.data[0] != status {
		t.Fatalf("CTAP cmd %x status %x wanted %x", code, reply.data[0], status)
	}
	var out map[int]cbor.RawMessage
	if status == 0 {
		check(t, decode.Unmarshal(reply.data[1:], &out))
	}
	return out
}
func reg(t *testing.T, v *transport, h []byte) ([]byte, *ecdsa.PublicKey) {
	t.Helper()
	return regUser(t, v, h, attrs{"id": []byte("account")})
}
func regUser(t *testing.T, v *transport, h []byte, user attrs) ([]byte, *ecdsa.PublicKey) {
	t.Helper()
	out := cmd(t, v, 1, fields{1: h, 2: attrs{"id": "localhost", "name": "Vault test"}, 3: user, 4: []params{{"public-key", -7}}, 6: attrs{"hmac-secret": true}, 7: attrs{"rk": true, "uv": true}}, 0)
	var ad []byte
	check(t, decode.Unmarshal(out[2], &ad))
	if len(ad) < 88 || ad[32] != 0xc5 || binary.BigEndian.Uint16(ad[53:55]) != 32 {
		t.Fatal("registration data")
	}
	var pub cose
	rest, e := decode.UnmarshalFirst(ad[87:], &pub)
	check(t, e)
	var ext map[string]bool
	check(t, decode.Unmarshal(rest, &ext))
	if !ext["hmac-secret"] || pub.Algorithm != -7 {
		t.Fatal("missing hmac-secret / ES256")
	}
	key, e := ecdsa.ParseUncompressedPublicKey(elliptic.P256(), append(append([]byte{4}, pub.X...), pub.Y...))
	check(t, e)
	return ad, key
}
func TestVault(t *testing.T) {
	v := fixture(t)
	cmd(t, v, 4, nil, 0)
	ad, key := reg(t, v, random(32))
	id := ad[55:87]
	// Reopen with a fresh authenticator state.
	v.auth = newAuth(v.auth.store, v.auth.confirm)
	h := random(32)
	req := fields{1: "localhost", 2: h, 3: []desc{{"public-key", id}}}
	out := cmd(t, v, 2, req, 0)
	var signed, sig []byte
	check(t, decode.Unmarshal(out[2], &signed))
	check(t, decode.Unmarshal(out[3], &sig))
	digest := sha256.Sum256(append(signed, h...))
	if signed[32] != 5 || !ecdsa.VerifyASN1(key, digest[:], sig) {
		t.Fatal("bad signature")
	}
	req[1] = "wrong.localhost"
	cmd(t, v, 2, req, 0x2e)
	req[1] = "localhost"
	req[3] = []desc{{"public-key", random(32)}}
	cmd(t, v, 2, req, 0x2e)
	cmd(t, v, 1, fields{1: h, 2: attrs{"id": "localhost"}, 3: attrs{"id": []byte("user")}, 4: []params{{"public-key", -7}}, 5: []desc{{"public-key", id}}}, 0x19)
	v.auth.confirm = func(string, string) ([]byte, bool) { return nil, false }
	cmd(t, v, 2, fields{1: "localhost", 2: h}, 0x27)
	if m := v.invoke(message{0, slotHMAC, random(16)}); m.cmd != errorHID {
		t.Fatal("unapproved HMAC")
	}
}
func TestStorage(t *testing.T) {
	s := store{t.TempDir()}
	for _, p := range []string{"", "11111", "12a345", "1234567890123"} {
		if s.setup([]byte(p)) == nil {
			t.Fatal("invalid PIN accepted")
		}
	}
	pin := []byte(testPIN)
	check(t, s.setup(pin))
	if s.setup(pin) == nil {
		t.Fatal("overwrote existing credentials")
	}
	u, e := s.unlock(pin)
	check(t, e)
	b, e := s.read("vault.bin")
	check(t, e)
	if bytes.Contains(b, u.Legacy) || bytes.Contains(b, pin) {
		t.Fatal("unprotected data")
	}
	if _, e = s.unlock([]byte("130400")); e == nil {
		t.Fatal("wrong PIN")
	}
	if _, e = s.unlock(pin); e == nil {
		t.Fatal("retry delay missing")
	}
	check(t, os.Remove(filepath.Join(s.dir, "attempts")))
	b[len(b)-1] ^= 1
	check(t, s.write("vault.bin", b, false))
	if _, e = s.unlock(pin); e == nil {
		t.Fatal("tampering accepted")
	}
}
func TestHMAC(t *testing.T) {
	got, e := legacyMAC(bytes.Repeat([]byte{0x0b}, 20), []byte("Hi There"))
	check(t, e)
	if hex.EncodeToString(got) != "b617318655057264e28bc0b6fb378c8ef146be00" {
		t.Fatal("RFC 2202")
	}
	v := fixture(t)
	ad, _ := reg(t, v, random(32))
	u, e := v.auth.store.unlock([]byte(testPIN))
	check(t, e)
	challenge := random(64)
	expected, _ := legacyMAC(u.Legacy, challenge)
	if !bytes.Equal(v.invoke(message{0, slotHMAC, challenge}).data, expected) {
		t.Fatal("USB challenge")
	}
	var peer cose
	check(t, decode.Unmarshal(cmd(t, v, 6, fields{1: 1, 2: 2}, 0)[1], &peer))
	public, e := ecdh.P256().NewPublicKey(append(append([]byte{4}, peer.X...), peer.Y...))
	check(t, e)
	client, e := ecdh.P256().GenerateKey(rand.Reader)
	check(t, e)
	shared, e := client.ECDH(public)
	check(t, e)
	key := sha256.Sum256(shared)
	block, e := aes.NewCipher(key[:])
	check(t, e)
	for _, n := range []int{32, 64} {
		plain := random(n)
		enc := make([]byte, n)
		iv := make([]byte, 16)
		cipher.NewCBCEncrypter(block, iv).CryptBlocks(enc, plain)
		auth := mac(key[:], enc)[:16]
		ext := salts{pubKey(client.PublicKey().Bytes(), -25), enc, auth, 1}
		req := fields{1: "localhost", 2: random(32), 3: []desc{{"public-key", ad[55:87]}}, 4: attrs{"hmac-secret": ext}}
		var data []byte
		check(t, decode.Unmarshal(cmd(t, v, 2, req, 0)[2], &data))
		var result map[string][]byte
		check(t, decode.Unmarshal(data[37:], &result))
		raw := result["hmac-secret"]
		cipher.NewCBCDecrypter(block, iv).CryptBlocks(raw, raw)
		if len(raw) != n {
			t.Fatal("wrong size")
		}
		for i := 0; i < n; i += 32 {
			if !bytes.Equal(raw[i:i+32], mac(u.Keys[0].Secret, plain[i:i+32])) {
				t.Fatal("wrong PRF output")
			}
		}
		auth[0] ^= 1
		cmd(t, v, 2, req, 0x33)
	}
}
func TestFrames(t *testing.T) {
	v := fixture(t)
	for _, n := range []int{0, 57, 58, 116, 117, 4096} {
		data := random(n)
		if !bytes.Equal(exchange(t, v, message{v.cid, ping, data}).data, data) {
			t.Fatalf("PING length %d", n)
		}
	}
	frames := message{v.cid, ping, random(117)}.reports()
	v.receive(frames[0], time.Now())
	if m := v.receive(frames[2], time.Now()); m.cmd != errorHID || m.data[0] != 4 {
		t.Fatal("bad sequence accepted")
	}
	if m := v.receive(message{0, ping, nil}.reports()[0], time.Now()); m.cmd != errorHID || m.data[0] != 11 {
		t.Fatal("zero CID")
	}
	if m := v.receive(message{v.cid, cborHID, random(4097)}.reports()[0], time.Now()); m.cmd != errorHID || m.data[0] != 3 {
		t.Fatal("oversized message")
	}
}

// Only the test runner has this adapter. Browser-generated client data is
// bound to both requests. No signing key or PIN leaves the test process.
func TestBrowser(t *testing.T) {
	file := os.Getenv("VAULT_BROWSER_RESULT")
	if file == "" {
		t.Skip("run browser.py")
	}
	var hashes [][]byte
	check(t, json.Unmarshal([]byte(os.Getenv("VAULT_BROWSER_HASHES")), &hashes))
	if len(hashes) != 2 || len(hashes[0]) != 32 || len(hashes[1]) != 32 {
		t.Fatal("bad client hashes")
	}
	v := fixture(t)
	ad, pub := reg(t, v, hashes[0])
	assertion := cmd(t, v, 2, fields{1: "localhost", 2: hashes[1], 5: attrs{"uv": true}}, 0)
	var desc desc
	var signed, sig []byte
	check(t, decode.Unmarshal(assertion[1], &desc))
	check(t, decode.Unmarshal(assertion[2], &signed))
	check(t, decode.Unmarshal(assertion[3], &sig))
	key, e := x509.MarshalPKIXPublicKey(pub)
	check(t, e)
	raw, e := json.Marshal(map[string][]byte{"registered": ad, "id": desc.ID, "public": key, "signed": signed, "signature": sig})
	check(t, e)
	fileHandle, e := os.OpenFile(file, os.O_CREATE|os.O_EXCL|os.O_WRONLY, 0600)
	check(t, e)
	defer fileHandle.Close()
	_, e = fileHandle.Write(raw)
	check(t, e)
}
