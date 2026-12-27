// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package main

import (
	"bytes"
	"context"
	"encoding/binary"
	"io"
	"net"
	"os/exec"
	"testing"
	"time"
)

// Exercise the actual Python sender with a throwaway USB offer on loopback.
// Only the address routed by the socket is changed for this test.
func TestDeploymentDataPipe(t *testing.T) {
	if _, err := exec.LookPath("python3"); err != nil {
		t.Skip("Python unavailable")
	}
	const sender = `
import runpy, socket, sys
connect = runpy.run_path("../../../tools/diamond-debug.py")["connect_lan"]
network = socket.create_connection
socket.create_connection = lambda addr, **kw: network(("127.0.0.1", addr[1]), **kw)
fields = sys.stdin.buffer.read().split()
fields[0] = b"192.168.0.20"
if sys.argv[1] == "token":
    fields[2] = b"00" * 32
try:
    with connect(b" ".join(fields)) as channel:
        channel.sendall(bytes(range(256)) * 8192)
except OSError:
    if sys.argv[1] == "valid":
        raise
else:
    assert sys.argv[1] == "valid"
`
	for _, mode := range []string{"valid", "token", "offsite"} {
		t.Run(mode, func(t *testing.T) {
			listener, err := net.ListenTCP("tcp4", &net.TCPAddr{IP: net.IPv4(127, 0, 0, 1)})
			if err != nil {
				t.Fatal(err)
			}
			ctx, cancel := context.WithTimeout(context.Background(), 12*time.Second)
			defer cancel()
			r, w := io.Pipe()
			defer r.Close()
			done := make(chan error, 1)
			go func() {
				err := receiveDeployment(ctx, listener, w, func(ip net.IP) bool {
					return mode != "offsite" && ip.IsLoopback()
				})
				w.Close()
				done <- err
			}()
			var n uint16
			if err := binary.Read(r, binary.BigEndian, &n); err != nil || n == 0 || n > 2048 {
				t.Fatalf("bad offer length %d, %v", n, err)
			}
			offer := make([]byte, n)
			if _, err := io.ReadFull(r, offer); err != nil {
				t.Fatal(err)
			}
			cmd := exec.CommandContext(ctx, "python3", "-B", "-c", sender, mode)
			cmd.Stdin = bytes.NewReader(offer)
			var logs bytes.Buffer
			cmd.Stderr = &logs
			if err := cmd.Start(); err != nil {
				t.Fatal(err)
			}
			payload, err := io.ReadAll(r)
			if err != nil {
				t.Fatal(err)
			}
			if err := cmd.Wait(); err != nil {
				t.Fatalf("sender: %v %s", err, &logs)
			}
			err = <-done
			if mode != "valid" {
				if err == nil || len(payload) != 0 {
					t.Fatal("accepted unauthenticated bytes")
				}
				return
			}
			if err != nil || len(payload) != 2<<20 {
				t.Fatalf("received %d, %v", len(payload), err)
			}
			for i, b := range payload {
				if b != byte(i) {
					t.Fatalf("payload mismatch at %d", i)
				}
			}
		})
	}
}
