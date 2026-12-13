// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package main

import (
	"bytes"
	"context"
	"crypto/ed25519"
	"crypto/sha256"
	"encoding/binary"
	"os"
	"path/filepath"
	"strings"
	"testing"
)

func putAppsFixture(t *testing.T, path string, data []byte) {
	t.Helper()
	if err := os.MkdirAll(filepath.Dir(path), 0700); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(path, data, 0600); err != nil {
		t.Fatal(err)
	}
}

func standaloneAppsFixture(t *testing.T, board string) (root, path string, image []byte) {
	t.Helper()
	root = t.TempDir()
	support := filepath.Join(root, "build/package/tools/support/device")
	if board == "alcatel-pixi7" {
		for _, name := range []string{"device.json", "firehose/prog_firehose.mbn"} {
			data, err := os.ReadFile(filepath.Join("../../../device/alcatel-9006w", name))
			if err != nil {
				t.Fatal(err)
			}
			putAppsFixture(t, filepath.Join(support, "alcatel-9006w", name), data)
		}
	} else {
		loader := filepath.Join(support, board, "MVIIFlash.bin")
		data := []byte("test loader, never executed")
		putAppsFixture(t, loader, data)
		putAppsFixture(t, loader+".sha256", []byte(boardTestHash(data)+"  MVIIFlash.bin\n"))
	}
	path = filepath.Join(root, "build/package/arm/apps.img")
	image = boardTestApps()
	copy(image, "DMAPP003")
	image[8], image[9] = 32, 7
	binary.LittleEndian.PutUint32(image[1028:], 250) // Leave room for the appended hash tree.
	putAppsFixture(t, path, image)
	return root, path, image
}

func TestSharedAppsStandaloneCLI(t *testing.T) {
	for board, partition := range map[string]string{"alcatel-pixi7": "system", "j36-ultra": "ANDROID"} {
		t.Run(board, func(t *testing.T) {
			root, path, data := standaloneAppsFixture(t, board)
			digest := boardTestHash(data)
			putAppsFixture(t, path+".sha256", []byte(digest+"  apps.img\n"))
			check := func(extra ...string) {
				t.Helper()
				o, err := parseBoardOptions(append([]string{board, "apps", "--yes", "--dry-run"}, extra...))
				if err != nil {
					t.Fatal(err)
				}
				var out bytes.Buffer
				if err := executeBoardCommand(context.Background(), root, o, boardNoPromptReader{t}, &out, boardServices{}); err != nil {
					t.Fatal(err)
				}
				for _, want := range []string{path, digest, "Destination: " + partition + " (apps)", "Dry run passed"} {
					if !strings.Contains(out.String(), want) {
						t.Fatalf("missing %q in %s", want, out.String())
					}
				}
			}
			check()
			putAppsFixture(t, filepath.Join(filepath.Dir(path), board, "release.json"), []byte("stale board"))
			check()
			check("--package", filepath.Dir(path))
			data[len(data)-1] ^= 1
			putAppsFixture(t, path, data)
			if _, err := prepareBoardFlash(root, boardOptions{board: board, action: "apps"}); err == nil || !strings.Contains(err.Error(), "SHA-256 mismatch") {
				t.Fatalf("expected digest mismatch, got %v", err)
			}
		})
	}
}

func TestSharedAppsIndexLayout(t *testing.T) {
	root, path, data := standaloneAppsFixture(t, "j36-ultra")
	dir := filepath.Dir(path)
	putAppsFixture(t, filepath.Join(dir, "j36-ultra/release.json"), []byte("stale board"))
	legacy := filepath.Join(dir, "update/apps.ctw")
	full := filepath.Join(dir, "update/full/apps.ctw")
	for _, index := range []string{legacy, full} {
		putAppsFixture(t, index, []byte("invalid signature"))
		found, err := sharedAppsIndexPath(dir)
		if err != nil || found != index || !hasAppsMetadata(path) {
			t.Fatalf("expected %s, got %s, %v", index, found, err)
		}
		if _, err := prepareBoardFlash(root, boardOptions{board: "j36-ultra", action: "apps"}); err == nil || !strings.Contains(err.Error(), "invalid signed apps.ctw") {
			t.Fatalf("invalid index fell back to stale board, got %v", err)
		}
	}
	// A corrupt primary index must also take precedence over SHA256SUMS.
	putAppsFixture(t, filepath.Join(dir, "SHA256SUMS"), []byte(boardTestHash(data)+"  apps.img\n"))
	if _, err := sharedAppsDigest(path, uint64(len(data))); err == nil {
		t.Fatal("invalid signed index fell back to unsigned inventory")
	}
}

func TestSharedAppsRejectLinkedIndex(t *testing.T) {
	for _, rel := range []string{"update", "update/full", "update/full/apps.ctw", "update/apps.ctw"} {
		t.Run(rel, func(t *testing.T) {
			dir := t.TempDir()
			link := filepath.Join(dir, rel)
			if err := os.MkdirAll(filepath.Dir(link), 0700); err != nil {
				t.Fatal(err)
			}
			if err := os.Symlink(filepath.Join(dir, "absent"), link); err != nil {
				t.Skipf("symlink creation unavailable: %v", err)
			}
			if _, err := sharedAppsIndexPath(dir); err == nil || !hasAppsMetadata(filepath.Join(dir, sharedAppsName)) {
				t.Fatal("linked index allowed fallback")
			}
		})
	}
}

func TestSharedAppsIndexSignature(t *testing.T) {
	key := ed25519.NewKeyFromSeed(make([]byte, ed25519.SeedSize))
	public := key.Public().(ed25519.PublicKey)
	const size, version = 1 << 20, 7
	header := make([]byte, 64+sha256.Size)
	copy(header, "DMCTW003")
	header[8], header[9] = 1, 32
	binary.LittleEndian.PutUint64(header[12:], version)
	binary.LittleEndian.PutUint64(header[20:], size)
	binary.LittleEndian.PutUint32(header[28:], 4<<20)
	digest := sha256.Sum256(make([]byte, size))
	copy(header[32:], digest[:])
	copy(header[64:], digest[:])
	index := append(header, ed25519.Sign(key, header)...)
	if sum, err := verifyAppsIndex(index, size, version, public); err != nil || sum != boardTestHash(make([]byte, size)) {
		t.Fatalf("unexpected signed index digest %s, %v", sum, err)
	}
	if _, err := verifyAppsIndex(index, size, version+1, public); err == nil {
		t.Fatal("accepted another version")
	}
	if _, err := verifyAppsIndex(index, size+1, version, public); err == nil {
		t.Fatal("accepted another size")
	}
	index[32] ^= 1
	if _, err := verifyAppsIndex(index, size, version, public); err == nil {
		t.Fatal("accepted a changed digest")
	}
}
