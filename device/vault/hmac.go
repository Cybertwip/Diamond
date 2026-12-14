// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package main

import (
	"crypto/aes"
	"crypto/cipher"
	"crypto/ecdh"
	"crypto/hmac"
	"crypto/sha256"
	"github.com/fxamacker/cbor/v2"
)

func mac(key, data []byte) []byte {
	h := hmac.New(sha256.New, key)
	h.Write(data)
	return h.Sum(nil)
}

type cose struct {
	Type      int    `cbor:"1,keyasint"`
	Algorithm int    `cbor:"3,keyasint"`
	Curve     int    `cbor:"-1,keyasint"`
	X         []byte `cbor:"-2,keyasint"`
	Y         []byte `cbor:"-3,keyasint"`
}
type salts struct {
	Agreement cose   `cbor:"1,keyasint"`
	Encrypted []byte `cbor:"2,keyasint"`
	Auth      []byte `cbor:"3,keyasint"`
	Protocol  int    `cbor:"4,keyasint,omitempty"`
}

func pubKey(pub []byte, algorithm int) cose {
	return cose{2, algorithm, 1, pub[1:33], pub[33:65]}
}

// CTAP2 PIN/UV protocol 1, with a fresh zero IV for each message as
// specified by that protocol. Validate saltAuth before decrypting.
func hmacSecret(private *ecdh.PrivateKey, secret []byte, input cbor.RawMessage) ([]byte, byte) {
	var s salts
	if decode.Unmarshal(input, &s) != nil || s.Protocol > 1 || s.Protocol < 0 || len(secret) != 32 ||
		(len(s.Encrypted) != 32 && len(s.Encrypted) != 64) || len(s.Auth) != 16 {
		return nil, 0x02
	}
	p := s.Agreement
	if p.Type != 2 || p.Algorithm != -25 || p.Curve != 1 || len(p.X) != 32 || len(p.Y) != 32 {
		return nil, 0x02
	}
	public, e := ecdh.P256().NewPublicKey(append(append([]byte{4}, p.X...), p.Y...))
	if e != nil {
		return nil, 0x02
	}
	z, e := private.ECDH(public)
	if e != nil {
		return nil, 0x02
	}
	defer clear(z)
	key := sha256.Sum256(z)
	defer clear(key[:])
	if !hmac.Equal(mac(key[:], s.Encrypted)[:16], s.Auth) {
		return nil, 0x33
	}
	block, e := aes.NewCipher(key[:])
	if e != nil {
		return nil, 0x7f
	}
	iv := make([]byte, 16)
	plain := make([]byte, len(s.Encrypted))
	defer clear(plain)
	cipher.NewCBCDecrypter(block, iv).CryptBlocks(plain, s.Encrypted)
	out := make([]byte, len(plain))
	for i := 0; i < len(plain); i += 32 {
		copy(out[i:], mac(secret, plain[i:i+32]))
	}
	cipher.NewCBCEncrypter(block, iv).CryptBlocks(out, out)
	return out, 0
}
