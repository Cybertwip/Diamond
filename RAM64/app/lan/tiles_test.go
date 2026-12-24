package lan

import (
	"bytes"
	"encoding/binary"
	"math"
	"testing"
)

func TestHyperTiles(t *testing.T) {
	var p projection
	le := binary.LittleEndian
	run := func(b []byte) ([]byte, error) {
		le.PutUint32(b, tileMagic)
		got, _, err := p.read(bytes.NewReader(b), Limits{1, 4})
		return got, err
	}
	if _, err := run(frame(5, 1+3<<16, 1+2<<16, 0)); err == nil {
		t.Fatal("stale slot")
	}
	got, err := run(frame(5, 1, 1, 0, 1, 2))
	if err != nil || len(got) != 16 || le.Uint32(got) != tileMagic || le.Uint32(got[8:]) != 7 || le.Uint32(got[12:]) != math.Float32bits(3) {
		t.Fatal(got, err)
	}
	got, err = run(frame(5, 1+3<<16, 1+2<<16, 0))
	if err != nil || le.Uint32(got[12:]) != math.Float32bits(5) || p.tiles.pool.Stats().Shared != 8 {
		t.Fatal("reused", got, err)
	}
	for _, bad := range [][]byte{frame(5, 2+1<<16, 1+2<<16, 0), frame(5, 1+65535<<16, 1+2<<16, 0), frame(5, 1+1<<16, 1+2<<16, 0, 2)} {
		if _, err := run(bad); err == nil {
			t.Fatal("accepted invalid tile")
		}
	}
}

func TestHyperShard(t *testing.T) {
	// Width 192 does not divide a page evenly.
	const width = 192
	load := frame(8, q8Rows, q8Block, width)
	load = append(load, bytes.Repeat([]byte{128}, q8Rows*width)...)
	for range q8Rows * width / q8Block {
		load = binary.LittleEndian.AppendUint32(load, math.Float32bits(.5))
	}
	var p projection
	l := Limits{1, 32}
	if _, _, err := p.read(bytes.NewReader(load), l); err != nil {
		t.Fatal(err)
	}
	if p.usage.Resident >= p.usage.Logical/16 || p.usage.Shared == 0 {
		t.Fatal(p.usage)
	}
	t.Logf("Q8 shard payload %+v", p.usage)
	x := make([]float32, width)
	for i := range x {
		x[i] = 1
	}
	out, _, err := p.read(bytes.NewReader(frame(9, q8Rows, q8Block, width, x...)), l)
	if err != nil {
		t.Fatal(err)
	}
	for i := 0; i < q8Rows; i++ {
		if binary.LittleEndian.Uint32(out[8+4*i:]) != math.Float32bits(width/2) {
			t.Fatal(i)
		}
	}
}
