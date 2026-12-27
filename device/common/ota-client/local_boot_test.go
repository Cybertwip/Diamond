// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package main

import (
	"bytes"
	"context"
	"crypto/ed25519"
	"encoding/binary"
	"os"
	"path/filepath"
	"testing"
)

func (f *fixture) incomingBoot(root *os.File, image []byte) string {
	f.t.Helper()
	source, err := os.MkdirTemp(anchor(root), ".diamond-import-")
	if err != nil {
		f.t.Fatal(err)
	}
	if err := os.WriteFile(filepath.Join(source, "update.ctw"), image, 0600); err != nil {
		f.t.Fatal(err)
	}
	return source
}

func TestImportBootUsesNormalMediaReceipt(t *testing.T) {
	ctx := context.Background()
	for _, target := range []struct{ board, arch string }{
		{"j36-ultra", "arm"}, {"alcatel-pixi7", "arm64"},
	} {
		t.Run(target.board, func(t *testing.T) {
			f := newFixture(t, target.board, target.arch)
			root := testDir(t)
			// The installed apps marker can be newer than the board version.
			local := installed{95, 7}
			payload := make([]byte, blockSize+8)
			copy(payload, "ANDROID!")
			first := f.files[f.sign(boot, 8, payload)]
			source := f.incomingBoot(root, first)
			from, err := os.Stat(filepath.Join(source, "update.ctw"))
			if err != nil {
				t.Fatal(err)
			}
			if err := f.importBoot(ctx, root, source, local); err != nil {
				t.Fatal(err)
			}
			dest := filepath.Join(root.Name(), "update", "update.ctw")
			if to, err := os.Stat(dest); err != nil || !os.SameFile(from, to) {
				t.Fatal("failed to move the signed boot in place", err)
			}
			next := f.files[f.sign(boot, 8, []byte("ANDROID!conflict"))]
			source = f.incomingBoot(root, next)
			if err := f.importBoot(ctx, root, source, local); err == nil {
				t.Fatal("replaced a pending board update")
			}
			if data, err := os.ReadFile(dest); err != nil || !bytes.Equal(data, first) {
				t.Fatal("pending board update changed", err)
			}
			next = f.files[f.sign(boot, 9, []byte("ANDROID!next"))]
			source = f.incomingBoot(root, next)
			local.boot = 8
			if err := f.importBoot(ctx, root, source, local); err != nil {
				t.Fatal("failed to retire applied board update", err)
			}
			if data, err := os.ReadFile(dest); err != nil || !bytes.Equal(data, next) || len(f.calls) != 0 {
				t.Fatal("unexpected local board update", err, f.calls)
			}
		})
	}
}

func TestImportBootRejectsIncorrectImages(t *testing.T) {
	for _, what := range []string{
		"old", "same", "role", "architecture", "board", "signature", "length", "capacity", "overflow",
		"payload", "digest", "block", "truncated", "trailing", "magic", "apps", "stock", "symlink",
	} {
		t.Run(what, func(t *testing.T) {
			f := appFixture(t)
			root := testDir(t)
			current := installed{1, 5}
			data := f.files[f.sign(boot, 6, []byte("ANDROID!test"))]
			switch what {
			case "old":
				current.boot = 7
			case "same":
				current.boot = 6
			case "signature":
				data[100] ^= 1
			case "payload":
				data[len(data)-1] ^= 1
			case "truncated":
				data = data[:63]
			case "trailing":
				data = append(data, 0)
			case "magic":
				data = f.files[f.sign(boot, 6, []byte("not boot"))]
			case "length", "capacity", "overflow", "role", "architecture", "board", "digest", "block":
				switch what {
				case "capacity":
					binary.LittleEndian.PutUint64(data[20:], 9<<20+1)
				case "overflow":
					binary.LittleEndian.PutUint64(data[20:], ^uint64(0))
				default:
					offset := map[string]int{"role": 8, "architecture": 9, "board": 10, "length": 20, "digest": 32, "block": 64}[what]
					data[offset] ^= 1
				}
				copy(data[96:], ed25519.Sign(f.private, data[:96]))
			}
			source := f.incomingBoot(root, data)
			var err error
			switch what {
			case "apps":
				err = os.Mkdir(filepath.Join(source, "virtua"), 0700)
			case "stock":
				err = os.WriteFile(filepath.Join(source, "stock-boot.img"), []byte("stock"), 0600)
			case "symlink":
				path := filepath.Join(source, "update.ctw")
				other := filepath.Join(t.TempDir(), "external")
				if err = os.Rename(path, other); err == nil {
					err = os.Symlink(other, path)
				}
			}
			if err != nil {
				t.Fatal(err)
			}
			if err := f.importBoot(context.Background(), root, source, current); err == nil {
				t.Fatal("accepted invalid board update")
			}
			if _, err := os.Lstat(filepath.Join(root.Name(), "update")); !os.IsNotExist(err) {
				t.Fatal("published unverified files", err)
			}
		})
	}
}

func TestImportBootJ13RequiresPinnedStock(t *testing.T) {
	ctx := context.Background()
	f := newFixture(t, "joinet-j13", "arm")
	root := testDir(t)
	data := f.files[f.sign(boot, 7, []byte("ANDROID!test"))]
	source := f.incomingBoot(root, data)
	if err := f.importBoot(ctx, root, source, installed{3, 5}); err == nil {
		t.Fatal("accepted missing stock fallback")
	}
	path := filepath.Join(source, "stock-boot.img")
	if err := os.WriteFile(path, []byte("wrong"), 0600); err != nil {
		t.Fatal(err)
	}
	if err := os.Truncate(path, stockSize); err != nil {
		t.Fatal(err)
	}
	if err := f.importBoot(ctx, root, source, installed{3, 5}); err == nil {
		t.Fatal("accepted incorrect stock digest with matching size")
	}
	if _, err := os.Stat(filepath.Join(root.Name(), "update")); !os.IsNotExist(err) {
		t.Fatal("published incomplete J13 update", err)
	}
}
