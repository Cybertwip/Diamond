package hyperram

import (
	"bytes"
	"math/rand/v2"
	"testing"
)

func TestFirmwarePackets(t *testing.T) {
	src := bytes.Repeat([]byte{3, 4, 5, 6}, 4096)
	expected := []byte{1, 0, 0, 0, 3, 4, 5, 6, 255, 15, 1, 0}
	p := New(PageSize)
	a := p.Put(src)
	if !bytes.Equal(a.data, expected) {
		t.Fatalf("unexpected RAM64 packet %x", a.data)
	}
	b := p.Put(src)
	src[0]++
	if a != b || p.Find(src) != nil || p.stats.Resident != 12 || p.stats.Logical != 2*PageSize || p.stats.Shared != PageSize {
		t.Fatal(p.stats)
	}
	scratch := make([]byte, PageSize)
	if a.View(scratch)[0] != 3 {
		t.Fatal("alias")
	}
	p.Release(a)
	p.Release(b)
	if p.stats != (Stats{}) || len(p.buckets) != 0 {
		t.Fatal("leaked page")
	}
	for _, bad := range [][]byte{{0, 0, 0, 0}, {5, 0, 0, 0}, {1, 0, 1, 0}, {1, 0, 0}, {1, 0, 0, 0, 1, 0, 0, 0}, append(bytes.Clone(expected), 0)} {
		if decode(scratch, bad) {
			t.Fatal("accepted malformed packet")
		}
	}
}

func TestRawSparseCapacityAndCollision(t *testing.T) {
	p := New(PageSize)
	src := make([]byte, PageSize)
	for i := 0; i < len(src); i += 4 {
		le.PutUint32(src[i:], uint32(i))
	}
	raw := p.Put(src)
	if raw == nil || len(raw.data) != PageSize || p.Put([]byte{3, 0, 1, 0}) != nil || p.stats.Resident != PageSize {
		t.Fatal(p.stats)
	}
	// Force a fingerprint collision to exercise exact verification.
	other := bytes.Clone(src)
	other[7]++
	h, _ := fingerprint(other)
	p.buckets[h] = raw
	if p.Find(other) != nil {
		t.Fatal("collision aliased different data")
	}
	delete(p.buckets, h)
	for range 15 {
		if p.Put(make([]byte, PageSize)) == nil {
			t.Fatal("zero page")
		}
	}
	before := p.Stats()
	if before.Zero != 15*PageSize || p.Put(src) != nil || p.Put(nil) != nil || p.Put(src[:3]) != nil || p.Stats() != before {
		t.Fatal(p.Stats())
	}
}

func TestRoundTrip(t *testing.T) {
	p := New(PageSize)
	r := rand.New(rand.NewPCG(1, 2))
	var scratch [PageSize]byte
	for n := 1; n <= 4096; n += 7 {
		b := make([]byte, 4*n)
		for i := 0; i < n; i++ {
			x := r.Uint32()
			if i%128 < 100 && n%2 == 1 {
				x = uint32(i % 7)
			}
			le.PutUint32(b[i*4:], x)
		}
		x := p.Put(b)
		if x == nil || p.Find(b) != x || !bytes.Equal(x.View(scratch[:]), b) {
			t.Fatal(n)
		}
		p.Release(x)
	}
}
