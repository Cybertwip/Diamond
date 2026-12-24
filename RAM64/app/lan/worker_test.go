package lan

import (
	"bytes"
	"encoding/binary"
	"math"
	"net/http"
	"net/http/httptest"
	"net/netip"
	"runtime"
	"testing"
	"time"

	"github.com/gorilla/websocket"
)

func frame(op, m, n, k uint32, values ...float32) []byte {
	var b bytes.Buffer
	binary.Write(&b, binary.LittleEndian, []uint32{magic, 1, op, m, n, k})
	binary.Write(&b, binary.LittleEndian, values)
	return b.Bytes()
}
func TestCalculate(t *testing.T) {
	limits := Limits{min(runtime.NumCPU(), 3), 64}
	for _, tc := range []struct {
		op, k uint32
		want  []float32
	}{
		{4, 2, []float32{19, 22, 43, 50}},
		{5, 0, []float32{6, 8, 10, 12}},
		{6, 0, []float32{5, 12, 21, 32}},
	} {
		data := frame(tc.op, 2, 2, tc.k, 1, 2, 3, 4, 5, 6, 7, 8)
		got, err := calculate(data, limits)
		var want bytes.Buffer
		want.Write(data[:8])
		binary.Write(&want, binary.LittleEndian, tc.want)
		if err != nil || !bytes.Equal(got, want.Bytes()) {
			t.Errorf("operation %d failed: %v %x", tc.op, err, got)
		}
	}
	for _, data := range [][]byte{nil, frame(2, 1, 1, 0, 1, 2), frame(5, 1, 1, 1, 1, 2), frame(4, 512, 512, 512),
		frame(5, 1, 1, 0, 1), frame(5, 1, 1, 0, 1, float32(math.NaN())), frame(6, 1, 1, 0, math.MaxFloat32, 2)} {
		if _, err := calculate(data, limits); err == nil {
			t.Error("accepted malformed request")
		}
	}
	for _, l := range []Limits{{0, 64}, {1, 3}, {1, 1025}, {33, 144}} {
		if l.Valid() {
			t.Error("accepted invalid limits")
		}
	}
}
func TestBackground(t *testing.T) {
	var w Worker
	w.Configure(Limits{1, 64})
	defer w.Stop()
	for _, ip := range []string{"127.0.0.1", "example.invalid", "203.0.113.1", "10.0.0.1:1111", "::1"} {
		w.Found(ip, 4567)
	}
	if len(w.queue) != 0 {
		t.Fatal("invalid discovery accepted")
	}
	sockets := make(chan *websocket.Conn, 1)
	server := httptest.NewServer(http.HandlerFunc(func(rw http.ResponseWriter, r *http.Request) {
		if r.URL.RequestURI() != "/ram64/v1?cpus=1&mib=64&rank=1&hyper=1&q8=1" {
			t.Error("limits not applied")
		}
		upgrade := websocket.Upgrader{Subprotocols: []string{protocol}}
		conn, err := upgrade.Upgrade(rw, r, nil)
		if err != nil {
			t.Error(err)
			return
		}
		sockets <- conn
	}))
	defer server.Close()
	addr := netip.MustParseAddrPort(server.Listener.Addr().String())
	// Inject the loopback endpoint past the production private-LAN guard.
	w.queue <- addr
	var c *websocket.Conn
	select {
	case c = <-sockets:
	case <-time.After(4 * time.Second):
		t.Fatal("missing connection")
	}
	defer c.Close()
	exchange := func(typ int, data, want []byte) {
		t.Helper()
		c.SetReadDeadline(time.Now().Add(3 * time.Second))
		if err := c.WriteMessage(typ, data); err != nil {
			t.Fatal(err)
		}
		k, got, err := c.ReadMessage()
		if err != nil || k != typ || !bytes.Equal(got, want) {
			t.Fatalf("reply %x %v", got, err)
		}
	}
	exchange(1, []byte("Power Intelligence RAM64/1"), []byte("RAM64/1"))
	test := frame(5, 1, 1, 0, 1.25, 2)
	result := append(append([]byte{}, test[:8]...), 0, 0, 80, 64)
	exchange(2, test, result)
	// Neither the renderer nor the app timer runs during this session.
	for i := 0; i < 6; i++ {
		exchange(1, []byte("ping"), []byte("pong"))
		exchange(2, test, result)
	}
	exchange(1, []byte("ping"), []byte("pong"))
	if s := w.Snapshot(); !s.Running || s.Peer != "127.0.0.1" || s.Total != 6 {
		t.Fatal(s)
	}
	w.Configure(Limits{1, 64})
	exchange(1, []byte("ping"), []byte("pong"))
	w.Stop()
	if w.Snapshot().Running {
		t.Fatal("not stopped")
	}
	c.SetReadDeadline(time.Now().Add(time.Second))
	if _, _, err := c.ReadMessage(); err == nil {
		t.Fatal("worker kept connection after stop")
	} else if e, ok := err.(interface{ Timeout() bool }); ok && e.Timeout() {
		t.Fatal("worker did not close")
	}
}

func TestRank(t *testing.T) {
	values := make([]float32, 4096)
	for i := range values {
		values[i] = float32(i % 8)
	}
	data := frame(7, 64, 64, 0, values...)
	got, err := calculate(data, Limits{1, 4})
	if err != nil || len(got) != 8+4*4096 {
		t.Fatal("ranking refused", err)
	}
	for i := range values {
		pos := math.Float32frombits(binary.LittleEndian.Uint32(got[8+4*i:]))
		if pos != float32(7-i/512+i%512*8) {
			t.Fatalf("wrong rank %d %f", i, pos)
		}
	}
	for _, bad := range [][]byte{data[:len(data)-4], frame(7, 64, 64, 1, values...), frame(7, 1, 1, 0, 1)} {
		if _, err := calculate(bad, Limits{1, 4}); err == nil {
			t.Error("accepted invalid score tile")
		}
	}
	values[1] = float32(math.Inf(-1))
	if _, err := calculate(frame(7, 64, 64, 0, values...), Limits{1, 4}); err == nil {
		t.Error("accepted non-finite score")
	}
}

func attentionTile(m, n, k uint32) ([]byte, []float32) {
	values := make([]float32, m*k+k*n)
	for i := range values {
		values[i] = float32(i%39-14) / 17
	}
	want := make([]float32, m*n)
	for row := uint32(0); row < m; row++ {
		for col := uint32(0); col < n; col++ {
			for j := uint32(0); j < k; j++ {
				want[row*n+col] += float32(values[row*k+j] * values[m*k+j*n+col])
			}
		}
	}
	return frame(4, m, n, k, values...), want
}

func TestAttentionTile(t *testing.T) {
	for _, n := range []uint32{1, 3, 4, 7, 16, 17, 32} {
		packet, want := attentionTile(24, n, 128)
		got, err := calculate(packet, Limits{min(6, runtime.NumCPU()), 64})
		if err != nil {
			t.Fatal(n, err)
		}
		for i, v := range want {
			if binary.LittleEndian.Uint32(got[8+i*4:]) != math.Float32bits(v) {
				t.Fatalf("n=%d index=%d", n, i)
			}
		}
	}
}

func BenchmarkAttentionTile(b *testing.B) {
	packet, _ := attentionTile(24, 16, 64)
	limits := Limits{1, 64}
	b.ReportAllocs()
	for b.Loop() {
		if _, err := calculate(packet, limits); err != nil {
			b.Fatal(err)
		}
	}
}
