package lan

import (
	"diamond/ram64/lan/hyperram"
	"encoding/binary"
)

const tileMagic = 0x324c3652

// Volatile, per-connection directory. The three slots advance on every
// successful job, even when a full pool declines to retain an operand.
type tiles struct {
	pool  *hyperram.Pool
	slots [1024]*hyperram.Page
	next  int
}

func (t *tiles) run(data []byte, l Limits) ([]byte, error) {
	if len(data) < 24 || !l.Valid() {
		return nil, invalid
	}
	le := binary.LittleEndian
	op := le.Uint32(data[8:])
	m, n, k := int(le.Uint16(data[12:])), int(le.Uint16(data[16:])), le.Uint32(data[20:])
	if le.Uint32(data) != tileMagic || m < 1 || n < 1 || m > 512 || n > 512 || k > 512 ||
		!(op == 4 && k > 0 || (op == 5 || op == 6) && k == 0) {
		return nil, invalid
	}
	a, b := m*n, m*n
	if op == 4 {
		a, b = m*int(k), int(k)*n
	}
	if max(a, b, m*n) > 4096 {
		return nil, invalid
	}
	job := make([]byte, 24+4*(a+b))
	copy(job, data[:24])
	le.PutUint32(job, magic)
	le.PutUint32(job[12:], uint32(m))
	le.PutUint32(job[16:], uint32(n))
	pos := 24
	for i, dst := range [][]byte{job[24 : 24+a*4], job[24+a*4:]} {
		ref := int(le.Uint16(data[14+4*i:]))
		if ref == 0 {
			if len(data)-pos < len(dst) {
				return nil, invalid
			}
			copy(dst, data[pos:])
			pos += len(dst)
		} else {
			if ref > len(t.slots) || t.slots[ref-1] == nil {
				return nil, invalid
			}
			src := t.slots[ref-1].View(dst)
			if len(src) != len(dst) {
				return nil, invalid
			}
			copy(dst, src)
		}
	}
	if pos != len(data) {
		return nil, invalid
	}
	result, err := calculate(job, l)
	if err != nil {
		return nil, err
	}
	if t.pool == nil {
		// Reserve at most a quarter of the slider for retained tiles. At
		// 32 MiB the maximum Q8 shard is <9 MiB, independently bounded.
		t.pool = hyperram.New(int64(min(16, l.MiB/4)) << 20)
	}
	reply := make([]byte, len(result)+4)
	copy(reply, data[:8])
	copy(reply[12:], result[8:])
	for i, src := range [][]byte{job[24 : 24+a*4], job[24+a*4:], result[8:]} {
		t.pool.Release(t.slots[t.next])
		t.slots[t.next] = t.pool.Put(src)
		if t.slots[t.next] != nil {
			reply[8] |= 1 << i
		}
		t.next = (t.next + 1) % len(t.slots)
	}
	return reply, nil
}
