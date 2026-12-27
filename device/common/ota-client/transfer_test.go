// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package main

import (
	"bufio"
	"bytes"
	"compress/zlib"
	"context"
	"crypto/sha256"
	"encoding/binary"
	"fmt"
	"io"
	"math/rand"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"
)

func testLink(wire []byte, replies io.Writer) updateLink {
	return updateLink{reader: bufio.NewReader(bytes.NewReader(wire)), writer: replies,
		deadline: func(time.Time) error { return nil }, idle: time.Second}
}

func compressed(t *testing.T, data []byte) []byte {
	t.Helper()
	var b bytes.Buffer
	z := zlib.NewWriter(&b)
	if _, err := z.Write(data); err != nil {
		t.Fatal(err)
	}
	if err := z.Close(); err != nil {
		t.Fatal(err)
	}
	return b.Bytes()
}

func TestCompressedFrames(t *testing.T) {
	body := make([]byte, 3*transferWindow)
	rand.New(rand.NewSource(1)).Read(body[:transferWindow+1])
	z := compressed(t, body)
	for _, stream := range []bool{false, true} {
		var out, replies bytes.Buffer
		f := transferFile{size: uint64(len(body)), wire: uint64(len(z)), stream: stream}
		l := testLink(append(bytes.Clone(z), "COMMIT\n"...), &replies)
		err := l.receiveFile(context.Background(), &out, f)
		line, nextErr := l.reader.ReadString('\n')
		credit := ""
		if stream {
			credit = "READY\nREADY\n"
		}
		if err != nil || nextErr != nil || line != "COMMIT\n" || !bytes.Equal(out.Bytes(), body) || replies.String() != credit {
			t.Fatalf("stream=%t data=%d next=%q credits=%q err=%v", stream, out.Len(), line, &replies, err)
		}
	}
	bad := bytes.Clone(z)
	bad[len(bad)-1] ^= 1
	for _, tc := range []struct {
		wire []byte
		size int
	}{
		{z, len(body) - 1}, {z, len(body) + 1}, {bad, len(body)}, {z[:len(z)-1], len(body)},
		{append(bytes.Clone(z), 'x'), len(body)},
	} {
		var out bytes.Buffer
		l := testLink(tc.wire, io.Discard)
		f := transferFile{size: uint64(tc.size), wire: uint64(len(tc.wire))}
		if err := l.receiveFile(context.Background(), &out, f); err == nil || out.Len() > tc.size {
			t.Fatalf("unbounded or accepted invalid frame: %d, %v", out.Len(), err)
		}
	}
	for _, cmd := range []string{"ZFILE f 12", "ZSTREAM f 12 0", "ZFILE f 20 20", "ZFILE f 40000000 1", "REUSE f 800000 262145", "FILE f 1 2", "FILE f 0"} {
		if _, err := parseTransfer(strings.Fields(cmd)); err == nil {
			t.Fatalf("accepted %q", cmd)
		}
	}
}

func copyRecipe(path string, start, size, offset uint32, literals []byte) []byte {
	raw := make([]byte, 16)
	binary.LittleEndian.PutUint16(raw, 1)
	binary.LittleEndian.PutUint32(raw[2:], start)
	binary.LittleEndian.PutUint32(raw[6:], size)
	binary.LittleEndian.PutUint32(raw[10:], offset)
	binary.LittleEndian.PutUint16(raw[14:], uint16(len(path)))
	return append(append(raw, path...), literals...)
}

func TestRebuildConfinedToInstalledApps(t *testing.T) {
	ctx := context.Background()
	base := t.TempDir()
	root, err := openDir(base)
	if err != nil {
		t.Fatal(err)
	}
	defer root.Close()
	path := "opt/diamond/runtime/usr/bin/demo"
	name := filepath.Join(base, path)
	if err = os.MkdirAll(filepath.Dir(name), 0700); err != nil {
		t.Fatal(err)
	}
	if err = os.WriteFile(name, append([]byte("intro"), bytes.Repeat([]byte("x"), 1024)...), 0600); err != nil {
		t.Fatal(err)
	}
	if err = os.Symlink(name, name+".link"); err != nil {
		t.Fatal(err)
	}
	if err = os.Symlink(filepath.Dir(name), filepath.Dir(name)+".link"); err != nil {
		t.Fatal(err)
	}
	if err = os.WriteFile(filepath.Join(base, "private"), make([]byte, 1029), 0600); err != nil {
		t.Fatal(err)
	}
	gaps := []byte("abcdef")
	data := make([]byte, 1030)
	if !rebuildBlock(ctx, root, copyRecipe(path, 2, 1024, 5, gaps), data) || string(data) != "ab"+strings.Repeat("x", 1024)+"cdef" {
		t.Fatal("lost literal bytes or file offset")
	}
	for _, bad := range []string{path + ".link", filepath.Dir(path) + ".link/demo", "private", "opt/diamond/runtime/../../../private", path + "/../demo", "/" + path, path + "\x00"} {
		if rebuildBlock(ctx, root, copyRecipe(bad, 2, 1024, 5, gaps), data) {
			t.Fatalf("accepted path %q", bad)
		}
	}
	for _, bad := range [][]byte{{}, {1, 0}, copyRecipe(path, 2, 1024, 6, gaps), copyRecipe(path, 2, 1024, 5, nil),
		copyRecipe(path, ^uint32(0), 1024, 0, gaps), copyRecipe(path, 2, ^uint32(0), 0, gaps)} {
		if rebuildBlock(ctx, root, bad, data) {
			t.Fatal("invalid copy request")
		}
	}
}

func TestReuseRequiresIndexedBlockAndExactRetry(t *testing.T) {
	ctx := context.Background()
	raw := bytes.Repeat([]byte("x"), 4096)
	part := componentPart{sha256.Sum256(raw), len(raw)}
	name := fmt.Sprintf("virtua/%x.ctw", part.hash)
	recipe := compressed(t, copyRecipe("opt/diamond/runtime/missing", 0, 4096, 0, nil))
	f := transferFile{name: name, size: 4113, wire: uint64(len(recipe)), reuse: true}
	var r blockReuse
	if err := r.receive(ctx, testLink(recipe, io.Discard), io.Discard, f); err == nil {
		t.Fatal("no signed index")
	}
	r.indexes = map[string]*manifest{"virtua": {parts: []componentPart{part}}}
	for _, cmd := range []string{"FILE virtua/other 4113", "FILE " + name + " 4112", "REUSE " + name + " 4113 1", "COMMIT xx"} {
		var log bytes.Buffer
		l := testLink(append(bytes.Clone(recipe), cmd+"\n"...), &log)
		if err := r.receive(ctx, l, io.Discard, f); err == nil || log.String() != "MISS\n" {
			t.Fatalf("bad retry %s, %v", cmd, err)
		}
	}
}
