// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package main

import (
	"context"
	"encoding/binary"
	"fmt"
	"net"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"testing"
	"time"
)

func TestAVLimits(t *testing.T) {
	for _, test := range []struct {
		video, rate uint32
		pcm         int
		ok          bool
	}{
		{0, 0, 0, true}, {16, 48000, 4, true}, {0, 44100, 32768, true}, {maxPacket, 0, 0, true},
		{15, 0, 0, false}, {0, 48000, 3, false}, {0, 0, 4, false}, {16, 48000, 32772, false}, {0, 96000, 4, false},
	} {
		buf := make([]byte, 8+int(test.video)+test.pcm)
		binary.LittleEndian.PutUint32(buf, test.video)
		binary.LittleEndian.PutUint32(buf[4:], test.rate)
		if validAV(buf) != test.ok {
			t.Errorf("unexpected AV validation for %+v", test)
		}
	}
}

func TestVideoDiscovery(t *testing.T) {
	server, err := net.ListenPacket("udp4", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	defer server.Close()
	go videoDiscovery(server, func(ip net.IP) bool { return ip.IsLoopback() })
	peer, err := net.Dial("udp4", server.LocalAddr().String())
	if err != nil {
		t.Fatal(err)
	}
	defer peer.Close()
	peer.SetDeadline(time.Now().Add(time.Second))
	nonce := strings.Repeat("ab", 16)
	for _, q := range []string{updateProtocol + " FIND " + nonce, streamProtocol + " FIND invalid", streamProtocol + " FIND " + nonce} {
		if _, err = peer.Write([]byte(q)); err != nil {
			t.Fatal(err)
		}
	}
	var buf [100]byte
	n, err := peer.Read(buf[:])
	if err != nil || string(buf[:n]) != streamProtocol+" HERE "+nonce {
		t.Fatal("discovery", err, string(buf[:n]))
	}
}

// make test-stream launches this fixture with a throwaway key and the real C
// encoder. It serves an unpaired, a legacy and a duplex session on loopback.
func TestRustStream(t *testing.T) {
	dir := os.Getenv("DIAMOND_STREAM_TEST_DIR")
	if dir == "" {
		t.Skip("run make test-stream")
	}
	config, err := videoCertificate()
	if err != nil {
		t.Fatal(err)
	}
	ctx, cancel := context.WithTimeout(context.Background(), 20*time.Second)
	defer cancel()
	ln, err := net.ListenTCP("tcp4", &net.TCPAddr{IP: net.IPv4(127, 0, 0, 1)})
	if err != nil {
		t.Fatal(err)
	}
	defer ln.Close()
	ln.SetDeadline(time.Now().Add(20 * time.Second))
	address := filepath.Join(dir, "address")
	if err = os.WriteFile(address+".tmp", []byte(ln.Addr().String()), 0600); err != nil {
		t.Fatal(err)
	}
	if err = os.Rename(address+".tmp", address); err != nil {
		t.Fatal(err)
	}
	checks, captures := 0, 0
	v := videoService{config, func(key string) bool {
		if key != os.Getenv("DIAMOND_STREAM_TEST_KEY") {
			return false
		}
		checks++
		return checks <= 4 // authorise handshake + three pulls, then revoke
	}, make(chan struct{}, 1), func(ctx context.Context) *exec.Cmd {
		captures++
		cmd := exec.CommandContext(ctx, os.Getenv("DIAMOND_STREAM_ENCODER"), "--pull")
		cmd.Dir = dir
		return cmd
	}}
	for _, want := range []string{"stream host not paired", "stream stopped"} {
		conn, err := ln.Accept()
		if err != nil {
			t.Fatal(err)
		}
		err = v.session(ctx, conn)
		conn.Close()
		if fmt.Sprint(err) != want {
			t.Fatalf("want %q, got %v", want, err)
		}
	}
	if checks != 5 || captures != 1 {
		t.Fatal(checks, captures)
	}
	config.NextProtos = append([]string{duplexProtocol}, config.NextProtos...)
	v.paired = func(key string) bool {
		_, err := os.Stat(filepath.Join(dir, "revoked"))
		return key == os.Getenv("DIAMOND_STREAM_TEST_KEY") && os.IsNotExist(err)
	}
	conn, err := ln.Accept()
	if err != nil {
		t.Fatal(err)
	}
	err = v.session(ctx, conn)
	conn.Close()
	if fmt.Sprint(err) != "stream stopped" || captures != 2 {
		t.Fatalf("duplex revocation: %v after %d captures", err, captures)
	}
}
