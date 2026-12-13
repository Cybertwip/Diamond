// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package main

import (
	"bytes"
	"context"
	"crypto/ed25519"
	"crypto/sha256"
	"encoding/binary"
	"encoding/json"
	"fmt"
	"os"
	"path/filepath"
	"strings"
	"testing"
)

func (f *fixture) signComponent(slug string, version uint64, payload []byte) component {
	header := make([]byte, 104)
	copy(header, "DMCMP001")
	header[8] = f.bits
	le := binary.LittleEndian
	le.PutUint64(header[16:], version)
	le.PutUint64(header[24:], uint64(len(payload)))
	le.PutUint32(header[32:], blockSize)
	le.PutUint32(header[36:], 1)
	copy(header[40:], slug)
	files := map[string][]byte{}
	for start := 0; start < len(payload); start += blockSize {
		part := payload[start:min(start+blockSize, len(payload))]
		digest := sha256.Sum256(part)
		header = append(header, digest[:]...)
		tag := make([]byte, 17)
		copy(tag, "DMBLK003")
		tag[8] = f.bits
		le.PutUint64(tag[9:], version)
		files[fmt.Sprintf("%x.ctw", digest)] = append(tag, part...)
	}
	signed := append(header, ed25519.Sign(f.private, header)...)
	item := component{slug, image{fmt.Sprint(version), int64(len(payload)), fmt.Sprintf("%x", sha256.Sum256(signed))}}
	f.files[item.path("component.ctw")] = signed
	for name, data := range files {
		f.files[item.path(name)] = data
	}
	f.o.Components = append(f.o.Components, item)
	return item
}

func (f *fixture) recordVersion(slug string, version uint64) {
	f.t.Helper()
	if err := os.MkdirAll(f.componentDir, 0700); err != nil {
		f.t.Fatal(err)
	}
	if err := os.WriteFile(filepath.Join(f.componentDir, slug), []byte(fmt.Sprintln(version)), 0600); err != nil {
		f.t.Fatal(err)
	}
}

func TestConfirmedComponentUpdates(t *testing.T) {
	ctx := context.Background()
	f := newFixture(t, "alcatel-pixi7", "arm64")
	f.componentDir = filepath.Join(t.TempDir(), ".diamond-ctw")
	f.recordVersion("base", 5)
	f.recordVersion("camera", 13)
	f.recordVersion("phone", 8)
	full := f.sign(apps, 14, appData(1024, 64, 14))
	f.sign(boot, 6, []byte("ANDROID!pixi"))
	f.signComponent("camera", 12, make([]byte, 32))
	f.signComponent("music", 5, make([]byte, 32))
	phone := f.signComponent("phone", 9, make([]byte, 32))
	// All-zero and repeated blocks must be fetched once per component.
	books := f.signComponent("books", 10, make([]byte, 2*blockSize+17))
	local := installed{13, 5}
	if err := f.check(ctx, local); err != nil {
		t.Fatal(err)
	}
	got, err := decodeOffer(f.output.Bytes())
	if err != nil || got.Apps != nil || got.Boot == nil || len(got.Components) != 2 ||
		got.Components[0] != phone || got.Components[1] != books ||
		f.calls["/updates?board=alcatel-pixi7&arch=arm64&components=1"] != 1 || len(f.calls) != 4 || f.calls[full] != 0 {
		t.Fatalf("wrong component selection: %s, requests %v, error %v", f.output.String(), f.calls, err)
	}
	request := f.output.String()
	confirmed, err := f.confirm(ctx, local, request)
	if err != nil {
		t.Fatal(err)
	}
	root := testDir(t)
	if err := f.stage(ctx, root, confirmed, nil, local); err != nil {
		t.Fatal(err)
	}
	dir := filepath.Join(root.Name(), "update")
	check := func(path string, expected []byte) {
		t.Helper()
		data, err := os.ReadFile(filepath.Join(dir, path))
		if err != nil || !bytes.Equal(data, expected) {
			t.Fatalf("incorrect staged file %s: %v", path, err)
		}
	}
	for _, item := range []component{phone, books} {
		check(item.Slug+"/component.ctw", f.files[item.path(componentIndex)])
	}
	for _, size := range []int{blockSize, 17} {
		name := fmt.Sprintf("%x.ctw", sha256.Sum256(make([]byte, size)))
		check("books/"+name, f.files[books.path(name)])
		if f.calls[books.path(name)] != 1 {
			t.Fatal("duplicate or omitted block", f.calls)
		}
	}
	for _, name := range []string{"apps.ctw", "camera", "music"} {
		if _, err := os.Lstat(filepath.Join(dir, name)); !os.IsNotExist(err) {
			t.Fatal("unexpected download", name)
		}
	}
	f.o.Components = f.o.Components[:3]
	if _, err := f.confirm(ctx, local, request); err == nil {
		t.Fatal("accepted a changed component selection")
	}
	// High-water mark is already 13, but these two downloads are still pending.
	f.o = offer{}
	f.signComponent("neogeo", 15, make([]byte, 20))
	local.boot = 6
	if err := f.stage(ctx, root, f.o, nil, local); err == nil {
		t.Fatal("lost pending components")
	}
	f.recordVersion("phone", 9)
	f.recordVersion("books", 10)
	if err := f.stage(ctx, root, f.o, nil, local); err != nil {
		t.Fatal(err)
	}
	if entries, err := os.ReadDir(root.Name()); err != nil || len(entries) != 1 {
		t.Fatal("failed to retire the previous update", entries, err)
	}
	if _, err := os.Stat(filepath.Join(dir, "neogeo", componentIndex)); err != nil {
		t.Fatal(err)
	}
}

func TestComponentCompatibility(t *testing.T) {
	ctx := context.Background()
	f := newFixture(t, "joinet-j13", "arm")
	local := installed{3, 1}
	f.signComponent("books", 4, make([]byte, 84))
	f.sign(apps, 5, appData(1024, 32, 5))
	old := "/updates?board=joinet-j13&arch=arm"
	o, err := f.latest(ctx, local)
	if err != nil || f.calls[old] != 1 || len(o.Components) > 0 || o.Apps == nil {
		t.Fatalf("legacy boot received components: %+v %v", o, err)
	}
	f.componentDir = filepath.Join(t.TempDir(), ".diamond-ctw")
	o, err = f.latest(ctx, local)
	if err != nil || f.calls[old+"&components=1"] != 1 || len(o.Components) != 1 || o.Apps != nil {
		t.Fatalf("component verifier not detected: %+v %v", o, err)
	}
	f.o.Components = nil
	o, err = f.latest(ctx, local)
	if err != nil || o.Apps == nil {
		t.Fatal("legacy server offers unavailable", err)
	}
}

func TestRejectInvalidComponentOffers(t *testing.T) {
	f := newFixture(t, "j36-ultra", "arm")
	p := f.signComponent("books", 4, make([]byte, 96))
	reject := func(items ...component) {
		t.Helper()
		data, _ := json.Marshal(offer{Components: items})
		if _, err := decodeOffer(data); err == nil {
			t.Errorf("accepted %s", data)
		}
	}
	reject(p, p)
	for _, slug := range []string{"", "../books", "foo/bar", "--", "abc-", "a--b", "aB", "base", "full", strings.Repeat("x", 64)} {
		reject(component{slug, p.image})
	}
	for _, size := range []int64{0, 16, (2 << 30) + 1} {
		bad := p
		bad.Bytes = size
		reject(bad)
	}
	f.componentDir = filepath.Join(t.TempDir(), ".diamond-ctw")
	f.recordVersion("base", 2)
	f.recordVersion("books", 9)
	if _, err := f.latest(context.Background(), installed{5, 1}); err == nil {
		t.Fatal("accepted a component newer than the global marker")
	}
}

func TestRejectInvalidComponentSignaturesAndParts(t *testing.T) {
	for _, what := range []string{"magic", "arch", "padding", "version", "size", "block size", "file count", "slug", "signature", "digest", "extra bytes", "part arch", "old part", "part data", "missing part"} {
		t.Run(what, func(t *testing.T) {
			f := newFixture(t, "j36-ultra", "arm")
			f.componentDir = filepath.Join(t.TempDir(), ".diamond-ctw")
			payload := make([]byte, 64)
			item := f.signComponent("camera", 8, payload)
			key := item.path(componentIndex)
			signed := f.files[key]
			part := item.path(fmt.Sprintf("%x.ctw", sha256.Sum256(payload)))
			switch what {
			case "part arch":
				f.files[part][8] = 64
			case "old part":
				f.files[part][9] = 7
			case "part data":
				f.files[part][17] ^= 1
			case "missing part":
				delete(f.files, part)
			case "digest":
				signed[0] ^= 1
			case "extra bytes":
				f.files[key] = append(signed, 0)
			default:
				if what == "signature" {
					signed[len(signed)-1] ^= 1
				} else {
					offset := map[string]int{"magic": 0, "arch": 8, "padding": 15, "version": 16, "size": 24, "block size": 32, "file count": 36, "slug": 40}[what]
					signed[offset] ^= 1
					at := len(signed) - ed25519.SignatureSize
					copy(signed[at:], ed25519.Sign(f.private, signed[:at]))
				}
				f.o.Components[0].SHA256 = fmt.Sprintf("%x", sha256.Sum256(signed))
				f.files[f.o.Components[0].path(componentIndex)] = signed
			}
			root := testDir(t)
			if err := f.stage(context.Background(), root, f.o, nil, installed{2, 1}); err == nil {
				t.Fatal("accepted invalid component")
			}
			if entries, err := os.ReadDir(root.Name()); err != nil || len(entries) != 0 {
				t.Fatal("published incomplete update", entries, err)
			}
		})
	}
}

func TestDoNotRetireForeignOrTamperedComponents(t *testing.T) {
	for _, what := range []string{"extra file", "missing file", "symlink", "wrong signature", "changed payload"} {
		t.Run(what, func(t *testing.T) {
			f := newFixture(t, "j36-ultra", "arm")
			f.componentDir = filepath.Join(t.TempDir(), ".diamond-ctw")
			root := testDir(t)
			payload := make([]byte, 20)
			f.signComponent("books", 4, payload)
			if err := f.stage(context.Background(), root, f.o, nil, installed{3, 1}); err != nil {
				t.Fatal(err)
			}
			f.recordVersion("base", 3)
			f.recordVersion("books", 4)
			dir := filepath.Join(root.Name(), "update", "books")
			part := filepath.Join(dir, fmt.Sprintf("%x.ctw", sha256.Sum256(payload)))
			var err error
			switch what {
			case "extra file":
				err = os.WriteFile(filepath.Join(dir, "save"), []byte("keep"), 0600)
			case "missing file":
				err = os.Remove(part)
			case "changed payload":
				err = os.WriteFile(part, []byte("tamper"), 0600)
			case "wrong signature":
				err = os.WriteFile(filepath.Join(dir, componentIndex), make([]byte, 200), 0600)
			case "symlink":
				if err := os.Rename(dir, dir+".real"); err != nil {
					t.Fatal(err)
				}
				err = os.Symlink(dir+".real", dir)
			}
			if err != nil {
				t.Fatal(err)
			}
			f.o = offer{}
			f.signComponent("camera", 5, payload)
			if err := f.stage(context.Background(), root, f.o, nil, installed{4, 1}); err == nil {
				t.Fatal("retired untrusted files")
			}
			if _, err := os.Lstat(dir); err != nil {
				t.Fatal(err)
			}
		})
	}
}
