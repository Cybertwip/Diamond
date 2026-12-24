package lan

import (
	"diamond/ram64/lan/hyperram"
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
	tiles          tiles
	packed, scales []*hyperram.Page
	usage          hyperram.Stats
	width          int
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
// resident pages, keeping even a replacement under the memory slider.
func (p *projection) read(r io.Reader, l Limits) (reply []byte, solved bool, err error) {
	var h [24]byte
	if _, err = io.ReadFull(r, h[:]); err != nil || !l.Valid() {
		return nil, false, invalid
	}
	word := func(i int) uint32 { return binary.LittleEndian.Uint32(h[i*4:]) }
	op, width := word(2), int(word(5))
	if word(0) == tileMagic || op != 8 && op != 9 {
		body, err := io.ReadAll(io.LimitReader(r, 32769))
		if err != nil || len(body) > 32768 {
			return nil, false, invalid
		}
		if word(0) == tileMagic {
			out, err := p.tiles.run(append(h[:], body...), l)
			return out, err == nil, err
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
		*p = projection{tiles: p.tiles}
		// Keep row boundaries intact for SIMD. The two sections arrive in
		// sequence. Never allocate an uncompressed copy of the whole shard.
		pool := hyperram.New(9 << 20)
		per := hyperram.PageSize / width
		var buf [hyperram.PageSize]byte
		var packed, scales []*hyperram.Page
		for section, bytesPerRow := range []int{width, width / q8Block * 4} {
			for first := 0; first < q8Rows; first += per {
				data := buf[:min(per, q8Rows-first)*bytesPerRow]
				if _, err = io.ReadFull(r, data); err != nil {
					return nil, false, invalid
				}
				if section == 1 {
					for off := 0; off < len(data); off += 4 {
						if binary.LittleEndian.Uint32(data[off:])&0x7f800000 == 0x7f800000 {
							return nil, false, invalid
						}
					}
				}
				page := pool.Put(data)
				if page == nil {
					return nil, false, invalid
				}
				if section == 0 {
					packed = append(packed, page)
				} else {
					scales = append(scales, page)
				}
			}
		}
		if !complete() {
			return nil, false, invalid
		}
		p.packed, p.scales, p.width, p.usage = packed, scales, width, pool.Stats()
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
		per := hyperram.PageSize / width
		var weights [hyperram.PageSize]byte
		var b [hyperram.PageSize / q8Block * 4]byte
		var scales [hyperram.PageSize / q8Block]float32
		for j := i; j < len(p.packed); j += l.CPUs {
			first := j * per
			rows := min(per, q8Rows-first)
			values := p.packed[j].View(weights[:])
			factors := scales[:rows*width/q8Block]
			finiteFloats(factors, p.scales[j].View(b[:]))
			projectRows(out[first:first+rows], x, values, factors)
		}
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
