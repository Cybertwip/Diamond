package main

import (
	"bytes"
	"compress/gzip"
	"crypto/sha256"
	"encoding/binary"
	"fmt"
	"os"
	"path/filepath"
	"strings"
	"testing"
)

// Use a fixture with a two-level tree, so the reversed on-disk level order
// and the MiB padding are both exercised.
func boardVerityFixture() ([]byte, map[string]string) {
	data := make([]byte, 256*4096)
	for i := range data {
		data[i] = byte(i % 251)
	}
	uuid := []byte{1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16}
	copy(data[1128:1144], uuid)
	binary.LittleEndian.PutUint32(data[1028:1032], 256)
	binary.LittleEndian.PutUint32(data[1048:1052], 2)
	binary.LittleEndian.PutUint16(data[1080:1082], 0xef53)
	copy(data[1144:1160], "DIAMOND_APPS\x00\x00\x00\x00")
	salt := bytes.Repeat([]byte{0x37}, 32)
	digest := func(b []byte) [32]byte { return sha256.Sum256(append(append([]byte{}, salt...), b...)) }
	leaves := make([]byte, 8192)
	for i := 0; i < 256; i++ {
		h := digest(data[i*4096 : (i+1)*4096])
		copy(leaves[i*32:], h[:])
	}
	parent := make([]byte, 4096)
	for i := 0; i < 2; i++ {
		h := digest(leaves[i*4096 : (i+1)*4096])
		copy(parent[i*32:], h[:])
	}
	root := digest(parent)
	image := make([]byte, 2*1024*1024)
	copy(image, data)
	copy(image[len(data):], parent)
	copy(image[len(data)+4096:], leaves)
	fields := map[string]string{"board": "alcatel-pixi7", "architecture": "arm", "start_sector": "256", "num_sectors": "4096", "filesystem_uuid": "01020304-0506-0708-090a-0b0c0d0e0f10", "release_id": strings.Repeat("1", 64), "manifest_sha256": strings.Repeat("2", 64), "verity_data_blocks": "256", "verity_root_hash": fmt.Sprintf("%x", root), "verity_salt": fmt.Sprintf("%x", salt)}
	return image, fields
}
func TestBoardVerityFullVerification(t *testing.T) {
	image, fields := boardVerityFixture()
	verify := func(data []byte, values map[string]string) error {
		return boardVerifySealedApps(bytes.NewReader(data), uint64(len(data)), 256, data[1128:1144], 256, 4096, values)
	}
	if err := verify(image, fields); err != nil {
		t.Fatal(err)
	}
	for _, off := range []int{8192, 1048576, 1052672, 1060864, 2097151} {
		t.Run(fmt.Sprint(off), func(t *testing.T) {
			bad := append([]byte(nil), image...)
			bad[off] ^= 1
			if err := verify(bad, fields); err == nil {
				t.Fatal("corruption accepted")
			}
		})
	}
	for _, key := range []string{"verity_root_hash", "verity_salt", "verity_data_blocks", "filesystem_uuid", "start_sector", "num_sectors", "board"} {
		t.Run(key, func(t *testing.T) {
			bad := map[string]string{}
			for k, v := range fields {
				bad[k] = v
			}
			bad[key] = strings.Repeat("0", 64)
			if err := verify(image, bad); err == nil {
				t.Fatal("wrong boot pin accepted")
			}
		})
	}
	if err := verify(image[:len(image)-4096], fields); err == nil {
		t.Fatal("truncation accepted")
	}
}
func boardVerityBoot(t *testing.T, pin string, entries []string) string {
	t.Helper()
	var archive bytes.Buffer
	entry := func(name, content string, mode uint32) {
		fmt.Fprintf(&archive, "070701%08x%08x%08x%08x%08x%08x%08x%08x%08x%08x%08x%08x%08x", 1, mode, 0, 0, 1, 0, len(content), 0, 0, 0, 0, len(name)+1, 0)
		archive.WriteString(name)
		archive.WriteByte(0)
		for archive.Len()%4 != 0 {
			archive.WriteByte(0)
		}
		archive.WriteString(content)
		for archive.Len()%4 != 0 {
			archive.WriteByte(0)
		}
	}
	for _, s := range entries {
		entry(pin, s, 0100644)
	}
	entry("TRAILER!!!", "", 0)
	var compressed bytes.Buffer
	z := gzip.NewWriter(&compressed)
	if _, err := z.Write(archive.Bytes()); err != nil {
		t.Fatal(err)
	}
	if err := z.Close(); err != nil {
		t.Fatal(err)
	}
	boot := make([]byte, 4096+(compressed.Len()+2047)/2048*2048)
	copy(boot, "ANDROID!")
	binary.LittleEndian.PutUint32(boot[8:12], 512)
	binary.LittleEndian.PutUint32(boot[16:20], uint32(compressed.Len()))
	binary.LittleEndian.PutUint32(boot[36:40], 2048)
	copy(boot[4096:], compressed.Bytes())
	path := filepath.Join(t.TempDir(), "boot.img")
	if err := os.WriteFile(path, boot, 0600); err != nil {
		t.Fatal(err)
	}
	return path
}
func TestBoardVerityBootPin(t *testing.T) {
	_, want := boardVerityFixture()
	var s strings.Builder
	for k, v := range want {
		fmt.Fprintf(&s, "%s=%s\n", k, v)
	}
	config := s.String()
	for _, pin := range []string{diamondImages.pin, legacyImages.pin} {
		path := boardVerityBoot(t, pin, []string{config})
		got, err := boardReadVerityPin(path, pin)
		if err != nil {
			t.Fatal(err)
		}
		for k, v := range want {
			if got[k] != v {
				t.Fatalf("%s differs", k)
			}
		}
		if pin == legacyImages.pin {
			if _, err := boardReadVerityPin(path, diamondImages.pin); err == nil {
				t.Fatal("accepted a boot pin from another package format")
			}
		}
	}
	for _, entries := range [][]string{nil, {config, config}, {config + "board=other\n"}} {
		if _, err := boardReadVerityPin(boardVerityBoot(t, diamondImages.pin, entries), diamondImages.pin); err == nil {
			t.Fatal("invalid config accepted")
		}
	}
}
