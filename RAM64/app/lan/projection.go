package lan

import (
	"encoding/binary"
	"io"
	"math"
	"sync"
)

// Each connection can hold one volatile Q8 output shard. A load replaces it,
// never appends to it. There is no model identifier, tokenizer or file access.
const (
	q8Rows     = 4096
	q8Block    = 64
	q8MaxWidth = 2048
	q8MinMiB   = 32
	q8MaxFrame = 24 + q8Rows*q8MaxWidth*(q8Block+4)/q8Block
)

type projection struct {
	packed []byte
	scales []float32
	width  int
}

func finiteFloats(dst []float32, in []byte) bool {
	for i := range dst {
		v := binary.LittleEndian.Uint32(in[i*4:])
		if v&0x7f800000 == 0x7f800000 {
			return false
		}
		dst[i] = math.Float32frombits(v)
	}
	return true
}

// Accept exactly one complete frame. Stream large loads directly into the
// resident byte slice, keeping even a replacement under the memory slider.
func (p *projection) read(r io.Reader, l Limits) (reply []byte, solved bool, err error) {
	var h [24]byte
	if _, err = io.ReadFull(r, h[:]); err != nil || !l.Valid() {
		return nil, false, invalid
	}
	word := func(i int) uint32 { return binary.LittleEndian.Uint32(h[i*4:]) }
	op, width := word(2), int(word(5))
	if op != 8 && op != 9 {
		body, err := io.ReadAll(io.LimitReader(r, 32769))
		if err != nil || len(body) > 32768 {
			return nil, false, invalid
		}
		out, err := calculate(append(h[:], body...), l)
		return out, err == nil, err
	}
	if word(0) != magic || word(1) == 0 || word(3) != q8Rows || word(4) != q8Block ||
		l.MiB < q8MinMiB || width < q8Block || width > q8MaxWidth || width%q8Block != 0 {
		return nil, false, invalid
	}
	complete := func() bool {
		var extra [1]byte
		n, e := io.ReadFull(r, extra[:])
		return n == 0 && e == io.EOF
	}
	if op == 8 {
		*p = projection{}
		packed := make([]byte, q8Rows*width)
		scales := make([]float32, len(packed)/q8Block)
		b := make([]byte, len(scales)*4)
		if _, err = io.ReadFull(r, packed); err != nil {
			return nil, false, invalid
		}
		if _, err = io.ReadFull(r, b); err != nil || !complete() || !finiteFloats(scales, b) {
			return nil, false, invalid
		}
		*p = projection{packed, scales, width}
		return h[:8], false, nil
	}
	x, b := make([]float32, width), make([]byte, 4*width)
	if _, err = io.ReadFull(r, b); err != nil || p.width != width || !complete() || !finiteFloats(x, b) {
		return nil, false, invalid
	}
	out := make([]float32, q8Rows)
	var wg sync.WaitGroup
	run := func(i int) {
		defer wg.Done()
		begin, end := i*q8Rows/l.CPUs, (i+1)*q8Rows/l.CPUs
		projectRows(out[begin:end], x, p.packed[begin*width:], p.scales[begin*width/q8Block:])
	}
	wg.Add(l.CPUs)
	for i := 1; i < l.CPUs; i++ {
		go run(i)
	}
	run(0)
	wg.Wait()
	reply = make([]byte, 8+4*q8Rows)
	copy(reply, h[:8])
	for i, v := range out {
		bits := math.Float32bits(v)
		if bits&0x7f800000 == 0x7f800000 {
			return nil, false, invalid
		}
		binary.LittleEndian.PutUint32(reply[8+4*i:], bits)
	}
	return reply, true, nil
}

// Match the 32 accumulation lanes and reduction order of the decoder.
func projectPortable(out, x []float32, packed []byte, scales []float32) {
	for i := range out {
		var lanes [32]float32
		row := packed[i*len(x) : (i+1)*len(x)]
		for col, v := range x {
			w := (float32(row[col]) - 127) * scales[(i*len(x)+col)/q8Block]
			lanes[col&31] = float32(math.FMA(float64(w), float64(v), float64(lanes[col&31])))
		}
		for j := 0; j < 8; j++ {
			lanes[j] = (lanes[j] + lanes[j+8]) + (lanes[j+16] + lanes[j+24])
		}
		for j := 0; j < 4; j++ {
			lanes[j] += lanes[j+4]
		}
		out[i] = (lanes[0] + lanes[1]) + (lanes[2] + lanes[3])
	}
}
