// SPDX-License-Identifier: MPL-2.0
//go:build !android

package main

import (
	"context"
	"crypto/rand"
	"crypto/subtle"
	"diamond/hyper64/pool"
	"encoding/base64"
	"encoding/binary"
	"errors"
	"fmt"
	"io"
	"net"
	"os"
	"os/exec"
	"os/signal"
	"path/filepath"
	"runtime"
	"strconv"
	"strings"
	"sync/atomic"
	"time"
)

type sessionStats struct {
	operations atomic.Uint64
	puts       [3]atomic.Uint64
}

func (s *sessionStats) activity() string {
	return fmt.Sprintf("%d operations · blocks stored  RAM64=%d CPU64=%d VRAM64=%d",
		s.operations.Load(), s.puts[0].Load(), s.puts[1].Load(), s.puts[2].Load())
}

func serveClient(ctx context.Context, c net.Conn, token string, p *pool.Pool, stats *sessionStats) {
	defer c.Close()
	stop := context.AfterFunc(ctx, func() { c.Close() })
	defer stop()
	c.SetReadDeadline(time.Now().Add(3 * time.Second))
	var supplied [32]byte
	if _, err := io.ReadFull(c, supplied[:]); err != nil || subtle.ConstantTimeCompare(supplied[:], []byte(token)) != 1 {
		return
	}
	c.SetReadDeadline(time.Time{})
	if binary.Write(c, binary.BigEndian, p.Capacity) != nil {
		return
	}
	var header [5]byte
	buf := make([]byte, pool.Block)
	for {
		if _, err := io.ReadFull(c, header[:]); err != nil || header[0] < 1 || header[0] > 9 {
			return
		}
		op := (header[0]-1)%3 + 1
		k := pool.Key{Domain: (header[0] - 1) / 3, Index: binary.BigEndian.Uint32(header[1:])}
		if op == pool.Put {
			if _, err := io.ReadFull(c, buf); err != nil {
				return
			}
		}
		var status byte
		if p.Request(op, k, buf) {
			status = 1
			stats.operations.Add(1)
			if op == pool.Put {
				stats.puts[k.Domain].Add(1)
			}
		}
		if _, err := c.Write([]byte{status}); err != nil {
			return
		}
		if status != 0 && op == pool.Read {
			if _, err := c.Write(buf); err != nil {
				return
			}
		}
	}
}

func run(ctx context.Context, mb int, args []string, report pool.Progress) error {
	host := hostBytes()
	p := pool.New(mb)
	if p == nil || p.Budget > host {
		return errors.New("physical budget must be between 16 MiB and installed memory")
	}
	if len(args) == 0 {
		return p.Exhaust(ctx, report)
	}
	file, err := filepath.Abs(args[0])
	if err != nil {
		return err
	}
	if runtime.GOOS == "windows" && !strings.EqualFold(filepath.Ext(file), ".exe") {
		return errors.New("choose a Windows .exe")
	}
	l, err := net.Listen("tcp4", "127.0.0.1:0")
	if err != nil {
		return err
	}
	defer l.Close()
	var secret [24]byte
	if _, err = rand.Read(secret[:]); err != nil {
		return err
	}
	token := base64.StdEncoding.EncodeToString(secret[:])
	cmd := exec.CommandContext(ctx, file, args[1:]...)
	cmd.Stdin, cmd.Stdout, cmd.Stderr = os.Stdin, os.Stdout, os.Stderr
	cmd.Env = append(os.Environ(), "HYPERRAM_TOKEN="+token, fmt.Sprint("HYPERRAM_PORT=", l.Addr().(*net.TCPAddr).Port))
	for name, value := range map[string]uint64{"HOST_BYTES": host, "PHYSICAL_MB": uint64(mb), "PHYSICAL_BYTES": p.Budget, "FACTOR": pool.Factor, "MB": p.Capacity / pool.MiB, "BYTES": p.Capacity} {
		for _, prefix := range []string{"HYPER64_", "HYPERRAM_"} {
			cmd.Env = append(cmd.Env, prefix+name+"="+strconv.FormatUint(value, 10))
		}
	}
	var stats sessionStats
	serving, cancel := context.WithCancel(ctx)
	done := make(chan struct{})
	go func() {
		defer close(done)
		for {
			c, err := l.Accept()
			if err != nil {
				return
			}
			serveClient(serving, c, token, p, &stats)
		}
	}()
	defer func() { cancel(); l.Close(); <-done }()
	report(0, "Waiting for RAM64, CPU64 or VRAM64 requests")
	exit := make(chan error, 1)
	go func() { exit <- cmd.Run() }()
	tick := time.NewTicker(500 * time.Millisecond)
	defer tick.Stop()
	for {
		select {
		case err := <-exit:
			if err != nil {
				return err
			}
			if stats.operations.Load() == 0 {
				// In-process consumers such as Conquest use the budget
				// directly and need no loopback requests.
				report(100, "Program finished without block API requests")
				return nil
			}
			report(100, "Finished "+stats.activity())
			return nil
		case <-tick.C:
			report(0, stats.activity())
		}
	}
}

// Quoting in the graphical arguments field is parsed without a shell.
func split(s string) (out []string, err error) {
	var quote rune
	var token strings.Builder
	escaped, started := false, false
	for _, r := range s {
		switch {
		case escaped:
			token.WriteRune(r)
			escaped = false
		case r == '\\' && quote != '\'':
			escaped = true
		case r == quote && quote != 0:
			quote = 0
		case quote == 0 && (r == '"' || r == '\''):
			quote = r
		case quote == 0 && (r == ' ' || r == '\t' || r == '\n'):
			if started {
				out = append(out, token.String())
				token.Reset()
				started = false
			}
			continue
		default:
			token.WriteRune(r)
		}
		started = true
	}
	if quote != 0 || escaped {
		return nil, errors.New("unfinished quoting or escape")
	}
	if started {
		out = append(out, token.String())
	}
	return
}

func start() error {
	a := os.Args[1:]
	if len(a) == 0 {
		return gui()
	}
	if !(len(a) == 2 && a[0] == "--test" || len(a) >= 3 && a[0] == "--run") {
		return errors.New("Hyper64 --test PHYSICAL_MB | --run PHYSICAL_MB PROGRAM [ARG...]")
	}
	mb, err := strconv.Atoi(a[1])
	if err != nil {
		return err
	}
	ctx, cancel := signal.NotifyContext(context.Background(), os.Interrupt)
	defer cancel()
	return run(ctx, mb, a[2:], func(pct int, s string) {
		if pct%10 == 0 {
			fmt.Fprintf(os.Stderr, "%d%% %s\n", pct, s)
		}
	})
}
func main() {
	if err := start(); err != nil {
		fmt.Fprintln(os.Stderr, err)
		os.Exit(1)
	}
}
