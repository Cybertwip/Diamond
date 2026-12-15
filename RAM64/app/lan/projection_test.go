package lan

import (
	"bytes"
	"encoding/binary"
	"math"
	"runtime"
	"testing"
)

func makeLoad(k int) []byte {
	b := frame(8, q8Rows, q8Block, uint32(k))
	for i := 0; i < q8Rows*k; i++ {
		b = append(b, byte((i/k+i)%255))
	}
	for i := 0; i < q8Rows*k/q8Block; i++ {
		b = binary.LittleEndian.AppendUint32(b, math.Float32bits(float32(i%9+1)/128))
	}
	return b
}

func TestResidentProjection(t *testing.T) {
	l := Limits{min(3, runtime.NumCPU()), 32}
	var p projection
	k := 128
	x := make([]float32, k)
	for i := range x {
		x[i] = float32(i%31-15) / 32
	}
	query := frame(9, q8Rows, q8Block, uint32(k), x...)
	load := makeLoad(k)
	for _, data := range [][]byte{query, load[:len(load)-1], append(bytes.Clone(load), 0), frame(8, 4096, 64, 4096)} {
		if _, _, err := p.read(bytes.NewReader(data), l); err == nil {
			t.Fatal("accepted invalid frame")
		}
	}
	if _, _, err := p.read(bytes.NewReader(load), Limits{1, 16}); err == nil {
		t.Fatal("exceeded budget")
	}
	if ack, done, e := p.read(bytes.NewReader(load), l); e != nil || done || !bytes.Equal(ack, load[:8]) {
		t.Fatal("upload", done, e)
	}
	for repeat := 0; repeat < 2; repeat++ {
		x[0] = float32(repeat)
		buf := frame(9, q8Rows, q8Block, uint32(k), x...)
		out, solved, e := p.read(bytes.NewReader(buf), l)
		if e != nil || !solved || len(out) != 8+4*q8Rows {
			t.Fatal("compute", solved, e)
		}
		for i := 0; i < q8Rows; i++ {
			var want float32
			for j, v := range x {
				want += v * float32((i+i*k+j)%255-127) * float32((i*k/q8Block+j/q8Block)%9+1) / 128
			}
			got := math.Float32frombits(binary.LittleEndian.Uint32(out[8+i*4:]))
			if want != got {
				t.Fatalf("row %d got %v want %v", i, got, want)
			}
		}
	}
	binary.LittleEndian.PutUint32(query[24:], math.Float32bits(float32(math.NaN())))
	if _, _, err := p.read(bytes.NewReader(query), l); err == nil {
		t.Fatal("accepted bad input")
	}
	binary.LittleEndian.PutUint32(load[len(load)-4:], math.Float32bits(float32(math.Inf(1))))
	if _, _, err := p.read(bytes.NewReader(load), l); err == nil || p.width != 0 {
		t.Fatal("invalid replacement kept stale weights")
	}
}
