// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package main

import (
	"encoding/binary"
	"os"
	"time"
)

// OTP HMAC-SHA1 variable-length challenge on slot 2. The second interface
// exposes feature reports only. It has no keyboard or host provisioning path.
const otpFn = "/functions/hid.challenge"
const otpLink = cfg + "/hid.challenge"

var otpDescriptor = []byte{
	0x06, 0, 0xff, 0x09, 1, 0xa1, 1, 0x09, 2, 0x15, 0, 0x26, 0xff, 0, 0x75, 8, 0x95, 8, 0xb1, 2, 0xc0,
}

func addOTP() error {
	if err := os.Mkdir(gadget+otpFn, 0700); err != nil {
		return err
	}
	for name, b := range map[string][]byte{"no_out_endpoint": []byte("1"), "report_length": []byte("8"), "report_desc": otpDescriptor} {
		if err := os.WriteFile(gadget+otpFn+"/"+name, b, 0600); err != nil {
			return err
		}
	}
	return os.Symlink(gadget+otpFn, gadget+otpLink)
}

func crc(data []byte) uint16 {
	value := uint16(0xffff)
	for _, b := range data {
		value ^= uint16(b)
		for i := 0; i < 8; i++ {
			if value&1 == 1 {
				value = value>>1 ^ 0x8408
			} else {
				value >>= 1
			}
		}
	}
	return value
}

type feature [8]byte
type slot struct {
	frame    [70]byte
	next     byte
	expires  time.Time
	waiting  bool
	reply    []byte
	sequence byte
}

func (s *slot) set(p feature, now time.Time) []byte {
	n := p[7] & 0x1f
	if p[7] == 0x8f {
		*s = slot{}
		return nil
	}
	if s.waiting || s.reply != nil {
		return nil
	}
	if p[7]&0xe0 != 0x80 || n > 9 || (n != 0 && (s.next == 0 || n < s.next || now.After(s.expires))) {
		*s = slot{}
		return nil
	}
	// All-zero interior chunks may be omitted.
	if n == 0 {
		*s = slot{}
	}
	copy(s.frame[int(n)*7:], p[:7])
	s.next = n + 1
	s.expires = now.Add(2 * time.Second)
	if n != 9 {
		return nil
	}
	s.next = 0
	if s.frame[64] != 0x38 || crc(s.frame[:64]) != binary.LittleEndian.Uint16(s.frame[65:]) {
		return nil
	}
	end := 64
	// The variable-length slot strips trailing pad bytes (00, or 01 when
	// the challenge ends in 00). Full-length input must use a fixed slot.
	pad := s.frame[63]
	if pad == 0 || pad == 1 {
		for end > 0 && s.frame[end-1] == pad {
			end--
		}
	}
	s.waiting = true
	return append([]byte{}, s.frame[:end]...)
}

func (s *slot) complete(mac []byte) {
	if !s.waiting || len(mac) != 20 {
		*s = slot{}
		return
	}
	*s = slot{reply: binary.LittleEndian.AppendUint16(append([]byte{}, mac...), ^crc(mac))}
}
func (s *slot) get() feature {
	if s.waiting {
		return feature{7: 0x20}
	}
	if s.reply != nil {
		p := feature{7: 0x40 | s.sequence}
		if len(s.reply) == 0 {
			*s = slot{}
			p[7] = 0x40
			return p
		}
		n := copy(p[:7], s.reply)
		s.reply = s.reply[n:]
		s.sequence++
		return p
	}
	return feature{1: 1, 4: 1, 5: 2}
}

type featureEvent struct {
	round  uint32 // J13 feature transfers are prefetched over the report bridge.
	packet feature
	reply  chan feature
}
