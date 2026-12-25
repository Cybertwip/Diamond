// SPDX-License-Identifier: MPL-2.0
package pool

import (
	"bytes"
	"math/rand"
	"testing"
)

func TestPool(t *testing.T) {
	p := New(16)
	b, dst := make([]byte, Block), make([]byte, Block)
	rand.New(rand.NewSource(754)).Read(b)
	for i := uint32(0); i < 64; i++ {
		if !p.Request(Put, Key{0, i}, b) {
			t.Fatal(i)
		}
	}
	if p.stored != p.Budget || p.Request(Put, Key{1, 0}, b) || p.Request(Put, Key{3, 0}, b) {
		t.Fatal("Budget or Domain")
	}
	k := Key{0, 0}
	if !p.Request(Read, Key{1, 0}, dst) || !bytes.Equal(dst, make([]byte, Block)) {
		t.Fatal("namespace")
	}
	if !p.Request(Trim, k, nil) || !p.Request(Put, Key{1, 0}, dst) || !p.Request(Put, Key{2, 0}, dst) || p.Request(Put, Key{2, 0}, b) {
		t.Fatal("replacement limit")
	}
	if !p.Request(Read, Key{2, 0}, dst) || !bytes.Equal(dst, make([]byte, Block)) {
		t.Fatal("failed write mutated old Block")
	}
	if !p.Request(Read, Key{0, 1}, dst) || !bytes.Equal(dst, b) {
		t.Fatal("raw restore")
	}
}
