// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package main

import (
	"bytes"
	"context"
	"crypto/sha256"
	"fmt"
	"os"
	"path/filepath"
	"slices"
	"strings"
	"testing"
)

func (f *fixture) incoming(root *os.File, withBlocks ...string) string {
	f.t.Helper()
	source, err := os.MkdirTemp(anchor(root), ".diamond-import-")
	if err != nil {
		f.t.Fatal(err)
	}
	for _, item := range f.o.Components {
		dir := filepath.Join(source, item.Slug)
		if err := os.Mkdir(dir, 0700); err != nil {
			f.t.Fatal(err)
		}
		for path, data := range f.files {
			name, found := strings.CutPrefix(path, item.path(""))
			if !found || name != componentIndex && !slices.Contains(withBlocks, item.Slug) {
				continue
			}
			if err := os.WriteFile(filepath.Join(dir, name), data, 0600); err != nil {
				f.t.Fatal(err)
			}
		}
	}
	return source
}

func TestImportVerifiedChanges(t *testing.T) {
	ctx := context.Background()
	f := appFixture(t)
	root := testDir(t)
	app := f.signComponent("virtua", 7, make([]byte, 60))
	system := f.signComponent(systemRuntime, 7, make([]byte, 22))
	launch := f.signComponent(launcherRuntime, 7, make([]byte, 38))
	f.factory(fmt.Sprintf("%s %s\n", systemRuntime, f.contentID(system)))
	source := f.incoming(root, app.Slug, launcherRuntime)
	before, err := os.Stat(filepath.Join(source, app.Slug))
	if err != nil {
		t.Fatal(err)
	}
	if err := f.importComponents(ctx, root, source, installed{5, 1}); err != nil {
		t.Fatal(err)
	}
	dest := filepath.Join(root.Name(), "update")
	after, err := os.Stat(filepath.Join(dest, app.Slug))
	if err != nil || !os.SameFile(before, after) {
		t.Fatal("expected a verified move on the same volume", err)
	}
	if _, err := os.Stat(filepath.Join(dest, systemRuntime)); !os.IsNotExist(err) {
		t.Fatal("staged an unchanged runtime", err)
	}
	for _, part := range []component{app, launch} {
		got, err := os.ReadFile(filepath.Join(dest, part.Slug, componentIndex))
		if err != nil || !bytes.Equal(got, f.files[part.path(componentIndex)]) {
			t.Fatal("wrong staged index", err)
		}
	}
	pending := f.incoming(root, app.Slug, launcherRuntime)
	if err := f.importComponents(ctx, root, pending, installed{5, 1}); err == nil {
		t.Fatal("replaced a pending update")
	}
	f.recordVersion("base", 5)
	f.recordVersion(app.Slug, 7)
	f.recordVersion(launcherRuntime, 7)
	repeat := f.incoming(root)
	if err := f.importComponents(ctx, root, repeat, installed{7, 1}); err != nil {
		t.Fatal("rejected matching indexes", err)
	}
	if !strings.Contains(f.output.String(), "already up to date") {
		t.Fatal("did not report a no-op")
	}
	// A previous verified local update can be retired by the next import.
	f.o = offer{}
	f.signComponent(systemRuntime, 8, make([]byte, 20))
	f.signComponent("music", 8, make([]byte, 42))
	next := f.incoming(root, "music", systemRuntime)
	if err := f.importComponents(ctx, root, next, installed{7, 1}); err != nil {
		t.Fatal(err)
	}
	if _, err := os.Stat(filepath.Join(dest, app.Slug)); !os.IsNotExist(err) {
		t.Fatal("old app survived update staging", err)
	}
	if len(f.calls) != 0 {
		t.Fatal("import contacted online service", f.calls)
	}
}

func TestImportRejectsIncompleteOrForeignFiles(t *testing.T) {
	for _, what := range []string{
		"corrupt block", "missing block", "unsigned skipped runtime", "skipped blocks", "old runtime",
		"missing runtime", "orphan runtime", "raw files", "boot", "full", "unknown", "linked block", "extraneous file",
	} {
		t.Run(what, func(t *testing.T) {
			f := appFixture(t)
			root := testDir(t)
			payload := make([]byte, 40)
			if what != "orphan runtime" {
				f.signComponent("music", 8, payload)
			}
			if what != "missing runtime" {
				version := uint64(8)
				if what == "old runtime" {
					version--
				}
				runtime := f.signComponent(systemRuntime, version, make([]byte, 48))
				f.factory(fmt.Sprintf("%s %s\n", systemRuntime, f.contentID(runtime)))
				if what == "unsigned skipped runtime" {
					index := f.files[runtime.path(componentIndex)]
					index[len(index)-1] ^= 1
				}
			}
			blocks := []string{"music"}
			switch what {
			case "boot", "full", "unknown":
				f.signComponent(what, 8, payload)
			case "raw files":
				f.signComponent("usr-lib", 8, payload)
			case "skipped blocks":
				blocks = append(blocks, systemRuntime)
			}
			source := f.incoming(root, blocks...)
			part := filepath.Join(source, "music", fmt.Sprintf("%x.ctw", sha256.Sum256(payload)))
			var err error
			switch what {
			case "missing block":
				err = os.Remove(part)
			case "corrupt block":
				data := f.files[f.o.Components[0].path(filepath.Base(part))]
				data[17] ^= 1
				err = os.WriteFile(part, data, 0600)
			case "linked block":
				err = os.Symlink(part, filepath.Join(source, "music", "link"))
			case "extraneous file":
				err = os.WriteFile(filepath.Join(source, "update.ctw"), []byte("boot"), 0600)
			}
			if err != nil {
				t.Fatal(err)
			}
			if err := f.importComponents(context.Background(), root, source, installed{5, 1}); err == nil {
				t.Fatal("accepted invalid import")
			}
			if files, err := os.ReadDir(root.Name()); err != nil || len(files) != 1 || files[0].Name() != filepath.Base(source) {
				t.Fatal("published unverified update", files, err)
			}
		})
	}
}
