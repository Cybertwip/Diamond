// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package main

import (
	"encoding/binary"
	"time"
)

const (
	broadcast  uint32 = 0xffffffff
	ping              = 0x81
	initHID           = 0x86
	cborHID           = 0x90
	cancelHID         = 0x91
	keepAlive         = 0xbb
	errorHID          = 0xbf
	slotHMAC          = 0x01 // Internal slot job. Cannot be a CTAPHID initial command.
	maxMessage        = 4096
)

type report [64]byte
type message struct {
	cid  uint32
	cmd  byte
	data []byte
}

func (m message) reports() []report {
	var frames []report
	rest := m.data
	for i := 0; i == 0 || len(rest) > 0; i++ {
		var r report
		binary.BigEndian.PutUint32(r[:], m.cid)
		offset := 5
		if i == 0 {
			r[4] = m.cmd
			binary.BigEndian.PutUint16(r[5:], uint16(len(rest)))
			offset = 7
		} else {
			r[4] = byte(i - 1)
		}
		rest = rest[copy(r[offset:], rest):]
		frames = append(frames, r)
	}
	return frames
}

func failure(id uint32, code byte) message { return message{id, errorHID, []byte{code}} }

type assembly struct {
	message
	size    int
	next    byte
	expires time.Time
}

func (s *assembly) accept(r report, now time.Time) message {
	id := binary.BigEndian.Uint32(r[:])
	if s.cmd != 0 && id != s.cid {
		return failure(id, 6)
	}
	if r[4]&0x80 != 0 {
		if s.cmd != 0 && r[4] != initHID {
			*s = assembly{}
			return failure(id, 4)
		}
		*s = assembly{}
		size := int(binary.BigEndian.Uint16(r[5:]))
		if size > maxMessage {
			return failure(id, 3)
		}
		s.message = message{id, r[4], append([]byte(nil), r[7:7+min(size, 57)]...)}
		s.size = size
	} else {
		if s.cmd == 0 {
			return message{}
		}
		if r[4] != s.next {
			*s = assembly{}
			return failure(id, 4)
		}
		s.next++
		s.data = append(s.data, r[5:5+min(s.size-len(s.data), 59)]...)
	}
	if len(s.data) == s.size {
		m := s.message
		*s = assembly{}
		return m
	}
	s.expires = now.Add(3 * time.Second)
	return message{}
}

// The dashboard is the sole PIN source. One request can own the device at
// a time. UDC detach, cancellation and INIT invalidate the pending prompt.
type transport struct {
	cid  uint32
	rx   assembly
	auth *authenticator
}

func (t *transport) receive(r report, now time.Time) message {
	id := binary.BigEndian.Uint32(r[:])
	if id == 0 || (id != t.cid && !(id == broadcast && r[4] == initHID)) {
		return failure(id, 11)
	}
	if r[4] == initHID && binary.BigEndian.Uint16(r[5:]) != 8 {
		return failure(id, 3)
	}
	m := t.rx.accept(r, now)
	if m.cmd == initHID {
		if m.cid == broadcast {
			for {
				id = binary.BigEndian.Uint32(random(4))
				if id != 0 && id != broadcast && id != t.cid {
					break
				}
			}
			t.cid = id
		}
		m.data = append(binary.BigEndian.AppendUint32(m.data, id), 2, 1, 0, 0, 0x0c)
	}
	return m
}
func (t *transport) invoke(m message) message {
	switch m.cmd {
	case cborHID:
		m.data = t.auth.ctap(m.data)
	case slotHMAC:
		if len(m.data) > 64 {
			return failure(m.cid, 3)
		}
		vault, status := t.auth.authorize("HMAC", "USB")
		if status != 0 {
			return failure(m.cid, 0x7f)
		}
		defer vault.clearSecrets()
		mac, err := legacyMAC(vault.Legacy, m.data)
		if err != nil {
			return failure(m.cid, 0x7f)
		}
		m.data = mac
	case cancelHID:
		return message{}
	case initHID, ping, errorHID:
	default:
		return failure(m.cid, 1)
	}
	return m
}
