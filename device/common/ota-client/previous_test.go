// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package main

import (
	"bytes"
	"context"
	"crypto/sha256"
	"fmt"
	"os"
	"path/filepath"
	"testing"
)

func (f *fixture) initialStage(root *os.File) string {
	f.t.Helper()
	f.sign(boot, 5, []byte("ANDROID!first"))
	f.sign(apps, 9, appData(1024, f.bits, 9))
	if err := f.stage(context.Background(), root, f.o, nil, installed{}); err != nil {
		f.t.Fatal(err)
	}
	return filepath.Join(root.Name(), "update")
}

func TestRepeatedOTA(t *testing.T) {
	f := newFixture(t, "alcatel-pixi7", "arm64")
	root := testDir(t)
	dir := f.initialStage(root)
	firstPart := f.o.Apps.SHA256 + ".ctw"
	f.o = offer{}
	app := appData(2*blockSize+1, 64, 10)
	app[blockSize] = 22
	f.sign(apps, 10, app)
	current, err := os.CreateTemp(t.TempDir(), "installed")
	if err != nil {
		t.Fatal(err)
	}
	defer current.Close()
	if _, err := current.WriteAt(app[blockSize:2*blockSize], blockSize); err != nil {
		t.Fatal(err)
	}
	if err := f.stage(context.Background(), root, f.o, current, installed{9, 5}); err != nil {
		t.Fatal(err)
	}
	matchedPart := fmt.Sprintf("%x.ctw", sha256.Sum256(app[blockSize:2*blockSize]))
	for _, name := range []string{firstPart, matchedPart, "update.ctw"} {
		if _, err := os.Stat(filepath.Join(dir, name)); !os.IsNotExist(err) {
			t.Fatalf("unexpected %s: %v", name, err)
		}
	}
	f.o = offer{}
	f.sign(boot, 6, []byte("ANDROID!third"))
	if err := f.stage(context.Background(), root, f.o, nil, installed{11, 5}); err != nil {
		t.Fatal(err)
	}
	f.sign(boot, 7, []byte("ANDROID!fourth"))
	if err := f.stage(context.Background(), root, f.o, nil, installed{11, 6}); err != nil {
		t.Fatal(err)
	}
	expect := f.files[f.o.Boot.path("update.ctw")]
	got, err := os.ReadFile(filepath.Join(dir, "update.ctw"))
	if err != nil || !bytes.Equal(expect, got) {
		t.Fatal("latest boot missing", err)
	}
	if entries, err := os.ReadDir(root.Name()); err != nil || len(entries) != 1 {
		t.Fatal("stale downloads", entries, err)
	}
}

func TestProtectedPrevious(t *testing.T) {
	for _, what := range []string{"pending boot", "pending apps", "manual", "receipt", "other board", "other key", "extra", "unexpected part", "symlink", "hardlink", "bad app", "bad boot", "bad part", "missing part", "bad header", "download fails"} {
		t.Run(what, func(t *testing.T) {
			f := newFixture(t, "alcatel-pixi7", "arm")
			root := testDir(t)
			dir := f.initialStage(root)
			part := f.o.Apps.SHA256 + ".ctw"
			path := func(name string) string { return filepath.Join(dir, name) }
			remove := func(name string) {
				if err := os.Remove(path(name)); err != nil {
					t.Fatal(err)
				}
			}
			write := func(name string, data []byte) {
				if err := os.WriteFile(path(name), data, 0600); err != nil {
					t.Fatal(err)
				}
			}
			local := installed{9, 5}
			switch what {
			case "pending boot":
				local.boot--
			case "pending apps":
				local.apps--
			case "manual":
				remove(receipt)
			case "receipt":
				write(receipt, []byte("Diamond OTA 1"))
			case "other board":
				f.target, _ = boardTarget("j36-ultra", "arm")
			case "other key":
				f.key = newFixture(t, "alcatel-pixi7", "arm").key
			case "extra":
				write("notes.txt", []byte("keep"))
			case "unexpected part":
				write(fmt.Sprintf("%064d.ctw", 1), []byte("keep"))
				// Even a regenerated receipt must not authorize unrelated parts.
				remove(receipt)
				d, err := openDir(dir)
				if err != nil {
					t.Fatal(err)
				}
				defer d.Close()
				if err := f.mark(d, f.o); err != nil {
					t.Fatal(err)
				}
			case "symlink", "hardlink":
				external := filepath.Join(t.TempDir(), "data")
				if err := os.Rename(path(part), external); err != nil {
					t.Fatal(err)
				}
				link := os.Symlink
				if what == "hardlink" {
					link = os.Link
				}
				if err := link(external, path(part)); err != nil {
					t.Fatal(err)
				}
			case "bad app", "bad boot", "bad part", "bad header":
				name := map[string]string{"bad app": "apps.ctw", "bad boot": "update.ctw", "bad part": part, "bad header": "update.ctw"}[what]
				b, err := os.ReadFile(path(name))
				if err != nil {
					t.Fatal(err)
				}
				if what == "bad header" {
					b[97] ^= 1
				} else {
					b[len(b)-1] ^= 1
				}
				write(name, b)
			case "missing part":
				remove(part)
			}
			snapshot := func() string {
				entries, err := os.ReadDir(dir)
				if err != nil {
					t.Fatal(err)
				}
				hash := sha256.New()
				for _, e := range entries {
					b, err := os.ReadFile(path(e.Name()))
					if err != nil {
						t.Fatal(err)
					}
					fmt.Fprintf(hash, "%s/%d/%x", e.Name(), e.Type(), sha256.Sum256(b))
				}
				return fmt.Sprintf("%x", hash.Sum(nil))
			}
			before := snapshot()
			f.o = offer{}
			idx := f.sign(boot, 6, []byte("ANDROID!next"))
			if what == "download fails" {
				delete(f.files, idx)
			}
			if err := f.stage(context.Background(), root, f.o, nil, local); err == nil {
				t.Fatal("unexpected replacement")
			}
			if snapshot() != before {
				t.Fatal("changed previous download")
			}
			if entries, err := os.ReadDir(root.Name()); err != nil || len(entries) != 1 {
				t.Fatal(entries, err)
			}
		})
	}
}

func TestPreviousChangedAndRollback(t *testing.T) {
	f := newFixture(t, "alcatel-pixi7", "arm")
	root := testDir(t)
	dir := f.initialStage(root)
	old, err := f.prior(context.Background(), dir, installed{9, 5})
	if err != nil {
		t.Fatal(err)
	}
	defer old.dir.Close()
	if err := publish(root, filepath.Join(root.Name(), "missing"), dir, old); err == nil || !old.matches(dir) {
		t.Fatal("failed publication did not preserve original", err)
	}
	foreign := filepath.Join(dir, "other.txt")
	if err := os.WriteFile(foreign, []byte("keep"), 0600); err != nil {
		t.Fatal(err)
	}
	temp := filepath.Join(root.Name(), "new")
	if err := os.Mkdir(temp, 0700); err != nil {
		t.Fatal(err)
	}
	if err := publish(root, temp, dir, old); err == nil {
		t.Fatal("replaced modified directory")
	}
	if data, err := os.ReadFile(foreign); err != nil || string(data) != "keep" {
		t.Fatal("lost other content", err)
	}
}
