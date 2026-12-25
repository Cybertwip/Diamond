// SPDX-License-Identifier: MPL-2.0
package pool

import (
	"bytes"
	"compress/flate"
	"context"
	"encoding/binary"
	"errors"
	"fmt"
	"io"
)

const (
	MiB    = 1 << 20
	Block  = 256 << 10
	Factor = 16
)

var domains = [...]string{"RAM64", "CPU64", "VRAM64"}

type Key struct {
	Domain byte
	Index  uint32
}

// The three namespaces share one physical budget and one logical ceiling.
// A session serves one request at a time, including replacement and trim.
type Pool struct {
	Budget, Capacity, stored uint64
	pages                    map[Key][]byte
	buf                      bytes.Buffer
	compressor               *flate.Writer
}

func New(mb int) *Pool {
	if mb < 16 || mb > 1<<20 {
		return nil
	}
	Budget := uint64(mb) * MiB
	p := &Pool{Budget: Budget, Capacity: Budget * Factor, pages: make(map[Key][]byte)}
	p.compressor, _ = flate.NewWriter(&p.buf, flate.BestSpeed)
	return p
}

const (
	Put  = 1
	Read = 2
	Trim = 3
)

func (p *Pool) Request(op byte, k Key, b []byte) bool {
	if int(k.Domain) >= len(domains) || uint64(k.Index) >= p.Capacity/Block {
		return false
	}
	old := p.pages[k]
	switch op {
	case Put:
		if len(b) != Block || old == nil && uint64(len(p.pages)) >= p.Capacity/Block {
			return false
		}
		p.buf.Reset()
		p.compressor.Reset(&p.buf)
		if _, err := p.compressor.Write(b); err != nil {
			return false
		}
		if p.compressor.Close() != nil {
			return false
		}
		if p.buf.Len() < len(b) {
			b = p.buf.Bytes()
		}
		n := p.stored - uint64(len(old)) + uint64(len(b))
		if n > p.Budget {
			return false
		}
		p.pages[k] = bytes.Clone(b)
		p.stored = n
	case Read:
		if len(b) != Block {
			return false
		}
		switch len(old) {
		case 0:
			clear(b)
		case Block:
			copy(b, old)
		default:
			r := flate.NewReader(bytes.NewReader(old))
			defer r.Close()
			if _, err := io.ReadFull(r, b); err != nil {
				return false
			}
			var extra [1]byte
			if n, err := r.Read(extra[:]); n != 0 || err != io.EOF {
				return false
			}
		}
	case Trim:
		delete(p.pages, k)
		p.stored -= uint64(len(old))
	default:
		return false
	}
	return true
}

type Progress func(int, string)

func (p *Pool) Exhaust(ctx context.Context, report Progress) error {
	n := uint32(p.Capacity / Block)
	src, dst := make([]byte, Block), make([]byte, Block)
	last := -1
	for phase, action := range []string{"Writing", "Verifying"} {
		for i := uint32(0); i < n; i++ {
			if err := ctx.Err(); err != nil {
				return err
			}
			k := Key{byte(i % 3), i}
			// Distinct, compressible and nonzero, even at index zero.
			for j := 0; j < len(src); j += 4 {
				binary.LittleEndian.PutUint32(src[j:], i+1+uint32(j%128))
			}
			if phase == 0 && !p.Request(Put, k, src) {
				return fmt.Errorf("write refused at %d", i)
			}
			if phase == 1 && (!p.Request(Read, k, dst) || !bytes.Equal(src, dst)) {
				return fmt.Errorf("readback failed at %d", i)
			}
			pct := phase*50 + int((i+1)*50/n)
			if pct != last {
				report(pct, action+" "+domains[k.Domain])
				last = pct
			}
		}
		if phase == 0 && (p.Request(Put, Key{0, n}, src) || p.Request(Put, Key{1, 0}, src)) {
			return errors.New("logical overflow accepted")
		}
	}
	report(100, fmt.Sprintf("Verified %d MiB across RAM64, CPU64 and VRAM64", p.Capacity/MiB))
	return nil
}
