// Package lan serves the bounded RAM64 math protocol independently of the UI.
package lan

import (
	"context"
	"encoding/binary"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"math"
	"net/netip"
	"runtime"
	"slices"
	"sync"
	"time"

	"github.com/gorilla/websocket"
)

const protocol = "power-ram64.v1"
const magic = 0x314c3652

var invalid = errors.New("invalid RAM64 tile")

type Limits struct{ CPUs, MiB int }

func (l Limits) Valid() bool {
	return l.CPUs >= 1 && l.CPUs <= min(32, runtime.NumCPU()) && l.MiB >= 4*l.CPUs && l.MiB <= 1024
}

// The protocol permits one tile in flight. Its two inputs, output and wire
// buffers together fit well below the minimum 4 MiB pool. No idle allocation
// proportional to the configured ceiling is needed on memory-limited phones.
func calculate(data []byte, limits Limits) ([]byte, error) {
	if len(data) < 24 || len(data) > 32792 || !limits.Valid() {
		return nil, invalid
	}
	le := binary.LittleEndian
	word := func(i int) uint32 { return le.Uint32(data[i*4:]) }
	if word(0) != magic || word(1) == 0 {
		return nil, invalid
	}
	op, m, n, k := word(2), word(3), word(4), word(5)
	if op == 7 {
		// Rank an anonymous score tile. No model or vocabulary is needed.
		// Positions are relative to this tile only and fit exactly in FP32.
		if m != 64 || n != 64 || k != 0 || len(data) != 24+4*4096 {
			return nil, invalid
		}
		var scores [4096]float32
		var order [4096]int
		for i := range order {
			bits := word(6 + i)
			if bits&0x7f800000 == 0x7f800000 {
				return nil, invalid
			}
			scores[i], order[i] = math.Float32frombits(bits), i
		}
		slices.SortFunc(order[:], func(a, b int) int {
			if scores[a] > scores[b] {
				return -1
			}
			if scores[a] < scores[b] {
				return 1
			}
			return a - b
		})
		reply := make([]byte, 8+4*len(order))
		copy(reply, data[:8])
		for i, pos := range order {
			le.PutUint32(reply[8+4*i:], math.Float32bits(float32(pos)))
		}
		return reply, nil
	}
	if m < 1 || m > 512 || n < 1 || n > 512 || k > 512 || !(op == 4 && k > 0 || (op == 5 || op == 6) && k == 0) {
		return nil, invalid
	}
	a, b := m*n, m*n
	if op == 4 {
		a, b = m*k, k*n
	}
	if max(a, b, m*n) > 4096 || m*n*k > 131072 || len(data) != 24+int(a+b)*4 {
		return nil, invalid
	}
	if 2*(len(data)+8+int(m*n)*4) > limits.MiB<<20 {
		return nil, invalid
	}
	values := make([]float32, a+b)
	for i := range values {
		bits := word(i + 6)
		if bits&0x7f800000 == 0x7f800000 {
			return nil, invalid
		}
		values[i] = math.Float32frombits(bits)
	}
	left, right := values[:a], values[a:]
	reply := make([]byte, 8+m*n*4)
	copy(reply, data[:8])
	lanes := min(uint32(limits.CPUs), m)
	var wg sync.WaitGroup
	work := func(lane uint32) {
		defer wg.Done()
		for row := lane * m / lanes; row < (lane+1)*m/lanes; row++ {
			// Q*Kᵀ tiles use contiguous groups of key columns. Reuse each
			// query value four times, retaining the scalar accumulation order.
			col := uint32(0)
			if op == 4 {
				query := left[row*k : (row+1)*k]
				for ; col+4 <= n; col += 4 {
					var s0, s1, s2, s3 float32
					for j, x := range query {
						p := uint32(j)*n + col
						y := right[p : p+4]
						s0 += float32(x * y[0])
						s1 += float32(x * y[1])
						s2 += float32(x * y[2])
						s3 += float32(x * y[3])
					}
					p := 8 + 4*(row*n+col)
					out := reply[p : p+16]
					le.PutUint32(out, math.Float32bits(s0))
					le.PutUint32(out[4:], math.Float32bits(s1))
					le.PutUint32(out[8:], math.Float32bits(s2))
					le.PutUint32(out[12:], math.Float32bits(s3))
				}
			}
			for ; col < n; col++ {
				i := row*n + col
				var x float32
				switch op {
				case 4:
					for j := uint32(0); j < k; j++ {
						x += float32(left[row*k+j] * right[j*n+col])
					}
				case 5:
					x = left[i] + right[i]
				case 6:
					x = left[i] * right[i]
				}
				le.PutUint32(reply[8+4*i:], math.Float32bits(x))
			}
		}
	}
	wg.Add(int(lanes))
	for i := uint32(1); i < lanes; i++ {
		go work(i)
	}
	work(0)
	wg.Wait()
	for i := 8; i < len(reply); i += 4 {
		if le.Uint32(reply[i:])&0x7f800000 == 0x7f800000 {
			return nil, invalid
		}
	}
	return reply, nil
}

type State struct {
	Running bool       `json:"running"`
	Peer    string     `json:"peer"`
	Total   uint64     `json:"total"`
	Samples [61]uint64 `json:"samples"`
}
type Worker struct {
	mu     sync.Mutex
	limits Limits
	cancel context.CancelFunc
	queue  chan netip.AddrPort
	peer   string
	total  uint64
	last   [61]int64
	counts [61]uint64
}

func (w *Worker) Configure(l Limits) {
	w.mu.Lock()
	defer w.mu.Unlock()
	if w.limits == l {
		return
	}
	if w.cancel != nil {
		w.cancel()
	}
	w.limits, w.peer, w.cancel, w.queue = Limits{}, "", nil, nil
	if !l.Valid() {
		return
	}
	ctx, cancel := context.WithCancel(context.Background())
	queue := make(chan netip.AddrPort, 32)
	w.limits, w.queue, w.cancel = l, queue, cancel
	go func() {
		for {
			select {
			case <-ctx.Done():
				return
			case addr := <-queue:
				if ctx.Err() != nil {
					return
				}
				w.serve(ctx, addr, l)
				w.mu.Lock()
				if ctx.Err() == nil {
					w.peer = ""
				}
				w.mu.Unlock()
			}
		}
	}()
}
func (w *Worker) Stop() { w.Configure(Limits{}) }
func (w *Worker) Found(host string, port int) {
	ip, err := netip.ParseAddr(host)
	if err != nil || !ip.Is4() || !ip.IsPrivate() || port < 1024 || port > 65535 {
		return
	}
	w.mu.Lock()
	defer w.mu.Unlock()
	if w.peer != "" {
		return
	}
	select {
	case w.queue <- netip.AddrPortFrom(ip, uint16(port)):
	default:
	}
}
func (w *Worker) Snapshot() State {
	w.mu.Lock()
	defer w.mu.Unlock()
	s := State{Running: w.cancel != nil, Peer: w.peer, Total: w.total}
	now := time.Now().Unix()
	for i, t := range w.last {
		if age := now - t; age >= 1 && age <= 61 {
			s.Samples[61-age] = w.counts[i]
		}
	}
	return s
}
func (w *Worker) JSON() string { b, _ := json.Marshal(w.Snapshot()); return string(b) }
func (w *Worker) serve(ctx context.Context, addr netip.AddrPort, l Limits) {
	// Dial the discovered address directly. Never use an HTTP proxy or redirects.
	d := websocket.Dialer{HandshakeTimeout: 3 * time.Second, Subprotocols: []string{protocol}}
	url := fmt.Sprintf("ws://%s/ram64/v1?cpus=%d&mib=%d&rank=1&hyper=1", addr, l.CPUs, l.MiB)
	limit := int64(32792)
	if l.MiB >= q8MinMiB {
		url += "&q8=1"
		limit = q8MaxFrame
	}
	conn, _, err := d.DialContext(ctx, url, nil)
	if err != nil {
		return
	}
	defer conn.Close()
	stop := context.AfterFunc(ctx, func() { conn.Close() })
	defer stop()
	conn.SetReadLimit(limit)
	var shard projection
	if conn.Subprotocol() != protocol {
		return
	}
	greeted, verified := false, false
	for ctx.Err() == nil {
		timeout := 10 * time.Second
		if !verified {
			timeout = 4 * time.Second
		}
		conn.SetReadDeadline(time.Now().Add(timeout))
		typ, reader, err := conn.NextReader()
		if err != nil {
			return
		}
		var data, result []byte
		var solved bool
		if typ == websocket.TextMessage {
			data, err = io.ReadAll(io.LimitReader(reader, 64))
			if err != nil {
				return
			}
		}
		switch {
		case !greeted && typ == websocket.TextMessage && string(data) == "Power Intelligence RAM64/1":
			greeted = true
			result = []byte("RAM64/1")
		case greeted && typ == websocket.TextMessage && string(data) == "ping":
			result = []byte("pong")
		case greeted && typ == websocket.BinaryMessage:
			result, solved, err = shard.read(reader, l)
			if err != nil || !verified && !solved {
				return
			}
		default:
			return
		}
		conn.SetWriteDeadline(time.Now().Add(time.Second))
		if ctx.Err() != nil || conn.WriteMessage(typ, result) != nil {
			return
		}
		if !solved {
			continue
		}
		w.mu.Lock()
		if ctx.Err() == nil {
			if !verified {
				// Conquest's initial 1x1 probe is not a completed user job.
				verified = true
				w.peer = addr.Addr().String()
				for len(w.queue) > 0 {
					<-w.queue
				}
			} else {
				now := time.Now().Unix()
				i := now % 61
				if w.last[i] != now {
					w.last[i], w.counts[i] = now, 0
				}
				w.total++
				w.counts[i]++
			}
		}
		w.mu.Unlock()
	}
}
