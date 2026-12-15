// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package main

import (
	"bytes"
	"os"
	"path/filepath"
	"syscall"
	"testing"
	"testing/fstest"
)

func TestAudioFIFOFraming(t *testing.T) {
	dir := t.TempDir()
	if err := prepareAudioFIFO(dir); err != nil {
		t.Fatal(err)
	}
	path := filepath.Join(dir, "pcm")
	f, err := os.OpenFile(path, os.O_RDWR|syscall.O_NONBLOCK, 0)
	if err != nil {
		t.Fatal(err)
	}
	defer f.Close()
	if err := prepareAudioFIFO(dir); err != nil {
		t.Fatal(err)
	}
	a, _ := f.Stat()
	b, _ := os.Lstat(path)
	if !os.SameFile(a, b) || b.Mode().Perm() != 0622 {
		t.Fatal("changing FIFO on restart would strand running apps")
	}
	for _, n := range []int{2048, 80, 3, 2048} {
		chunk := bytes.Repeat([]byte{0x7c}, n)
		if _, err = f.Write(chunk); err != nil {
			t.Fatal(err)
		}
		var block audioBlock
		if err = readAudioBlock(f, &block); err != nil {
			t.Fatal(err)
		}
		var expected audioBlock
		copy(expected[:], chunk[:n&^3])
		if block != expected {
			t.Fatal("bad PCM frame or tail after short write", n)
		}
	}
}

func TestAudioRequiresActionsAndARealFIFO(t *testing.T) {
	dir := t.TempDir()
	path := filepath.Join(dir, "pcm")
	if err := os.WriteFile(path, []byte("preserve"), 0600); err != nil {
		t.Fatal(err)
	}
	if prepareAudioFIFO(dir) == nil {
		t.Fatal("accepted ordinary file")
	}
	if data, _ := os.ReadFile(path); string(data) != "preserve" {
		t.Fatal("unexpected file change")
	}
	root := fstest.MapFS{"sys/class/actsnd/actsnd/dev": {Data: []byte("14:1\n")}}
	if _, err := openActions(root); err == nil {
		t.Fatal("wrong device accepted")
	}
}
