// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
// Adapted from RAM64 firmware/hyper.c. Keep the portable copy in Diamond's
// RAM64/app/lan/hyperram identical.
//
// Package hyperram stores immutable, independently readable pages of 32-bit
// words. A pool has one writer. Published pages support concurrent readers.
package hyperram

import (
	"bytes"
	"encoding/binary"
)

const PageSize = 4096 * 4

// Stats counts live payload bytes, excluding indexes and transient scratch.
type Stats struct {
	Logical  int64 `json:"logical"`
	Resident int64 `json:"resident"`
	Shared   int64 `json:"shared"`
	Zero     int64 `json:"zero"`
}

type Pool struct {
	limit   int64
	stats   Stats
	buckets map[uint32]*Page
}

type Page struct {
	data []byte
	next *Page
	hash uint32
	size int
	refs int
}

func New(limit int64) *Pool {
	return &Pool{limit: limit, buckets: make(map[uint32]*Page)}
}
func (p *Pool) Stats() Stats { return p.stats }

var le = binary.LittleEndian

func fingerprint(src []byte) (uint32, bool) {
	h := uint32(2166136261)
	var nonzero uint32
	for len(src) >= 4 {
		word := le.Uint32(src)
		h = (h ^ word) * 16777619
		nonzero |= word
		src = src[4:]
	}
	return h ^ (h >> 16), nonzero == 0
}

// The dictionary and the overlapping copy semantics match RAM64. A page
// that would grow is kept raw and can be read without a scratch copy.
func encode(src []byte) []byte {
	var history [4096]uint16
	var buf [PageSize + 4]byte
	n, lit := 0, -1
	for i := 0; i < len(src); {
		word := le.Uint32(src[i:])
		h := (word * 2654435761) >> 20
		prev := 4 * (int(history[h]) - 1)
		history[h] = uint16(i/4 + 1)
		run := 0
		if prev >= 0 {
			for i+run < len(src) && le.Uint32(src[prev+run:]) == le.Uint32(src[i+run:]) {
				run += 4
			}
		}
		if run >= 12 {
			le.PutUint32(buf[n:], uint32((i-prev)/4)<<16|uint32(run/4))
			lit = -1
			i += run
		} else {
			if lit < 0 {
				lit = n
				n += 4
			}
			le.PutUint32(buf[lit:], uint32((n-lit)/4))
			le.PutUint32(buf[n:], word)
			i += 4
		}
		n += 4
		if n >= len(src) {
			return bytes.Clone(src)
		}
	}
	return bytes.Clone(buf[:n])
}

func decode(dst, src []byte) bool {
	n := 0
	for len(src) >= 4 {
		code := le.Uint32(src)
		src = src[4:]
		run, dist := int(code&65535)*4, int(code>>16)*4
		if run == 0 || run > len(dst)-n || dist > n {
			return false
		}
		if dist == 0 {
			if len(src) < run {
				return false
			}
			copy(dst[n:], src[:run])
			src = src[run:]
		} else {
			// Each copy can include bytes expanded by the previous copy.
			for done := 0; done < run; {
				done += copy(dst[n+done:n+run], dst[n-dist:n+done])
			}
		}
		n += run
	}
	return len(src) == 0 && n == len(dst)
}

// View returns a read-only slice until the next scratch use. Scratch must
// cover the logical page size. A nil result signals an invalid page.
func (x *Page) View(scratch []byte) []byte {
	if len(x.data) == x.size {
		return x.data
	}
	if len(scratch) < x.size {
		return nil
	}
	out := scratch[:x.size]
	if x.data == nil {
		clear(out)
	} else if !decode(out, x.data) {
		return nil
	}
	return out
}

func (p *Pool) lookup(src []byte, h uint32) *Page {
	var scratch [PageSize]byte
	for x := p.buckets[h]; x != nil; x = x.next {
		if len(src) == x.size && bytes.Equal(x.View(scratch[:]), src) {
			return x
		}
	}
	return nil
}

// Find compares every word even on a fingerprint match.
func (p *Pool) Find(src []byte) *Page {
	if len(src) == 0 || len(src) > PageSize || len(src)%4 != 0 {
		return nil
	}
	h, _ := fingerprint(src)
	return p.lookup(src, h)
}

// Put takes a snapshot or returns nil without changing the pool. The logical
// window is capped at 16 times the payload budget, even for sparse pages.
func (p *Pool) Put(src []byte) *Page {
	n := int64(len(src))
	if n == 0 || n > PageSize || n%4 != 0 || p.limit <= 0 || (p.stats.Logical+n+15)/16 > p.limit {
		return nil
	}
	h, zero := fingerprint(src)
	x := p.lookup(src, h)
	if x == nil {
		var data []byte
		if !zero {
			data = encode(src)
			if int64(len(data)) > p.limit-p.stats.Resident {
				return nil
			}
		}
		x = &Page{data: data, size: len(src), hash: h, next: p.buckets[h]}
		p.buckets[h] = x
		p.stats.Resident += int64(len(data))
	} else {
		p.stats.Shared += n
	}
	if zero {
		p.stats.Zero += n
	}
	x.refs++
	p.stats.Logical += n
	return x
}

// Release drops one retained reference. A caller must release only its own
// live references. Passing nil or a foreign page leaves the pool unchanged.
func (p *Pool) Release(x *Page) {
	if x == nil {
		return
	}
	head := p.buckets[x.hash]
	link := &head
	for *link != nil && *link != x {
		link = &(*link).next
	}
	if *link == nil {
		return
	}
	n := int64(x.size)
	p.stats.Logical -= n
	if x.data == nil {
		p.stats.Zero -= n
	}
	x.refs--
	if x.refs > 0 {
		p.stats.Shared -= n
		return
	}
	p.stats.Resident -= int64(len(x.data))
	*link = x.next
	x.next = nil
	if head == nil {
		delete(p.buckets, x.hash)
	} else {
		p.buckets[x.hash] = head
	}
}
