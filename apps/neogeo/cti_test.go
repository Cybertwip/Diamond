package main

import (
	"bytes"
	"crypto/ed25519"
	"crypto/rand"
	"crypto/sha256"
	"encoding/binary"
	"encoding/hex"
	"encoding/json"
	"image"
	"image/color"
	"image/png"
	"io"
	"os"
	"path/filepath"
	"testing"
)

func testGame(t *testing.T, priv ed25519.PrivateKey, version string) []byte {
	t.Helper()
	art := image.NewRGBA(image.Rect(0, 0, 1, 1))
	art.Set(0, 0, color.RGBA{12, 34, 56, 255})
	var cover bytes.Buffer
	if err := png.Encode(&cover, art); err != nil {
		t.Fatal(err)
	}
	elf := make([]byte, 52)
	copy(elf, []byte("\x7fELF\x01\x01"))
	elf[16] = 2
	elf[18] = 40
	m := manifest{Kind: "game", Slug: "rally", Title: "Rally", Version: version, Targets: []string{"arm32"}}
	var payload bytes.Buffer
	for _, item := range []struct {
		path string
		data []byte
	}{{"bin/arm32", elf}, {"cover.png", cover.Bytes()}, {"assets/one.txt", []byte("Game content")}} {
		h := sha256.Sum256(item.data)
		m.Files = append(m.Files, entry{item.path, int64(len(item.data)), hex.EncodeToString(h[:])})
		payload.Write(item.data)
	}
	body, err := json.Marshal(m)
	if err != nil {
		t.Fatal(err)
	}
	prefix := binary.LittleEndian.AppendUint32([]byte("NGCTI001"), uint32(len(body)))
	raw := append(prefix, body...)
	return append(append(raw, ed25519.Sign(priv, raw)...), payload.Bytes()...)
}

func TestGameTransaction(t *testing.T) {
	key, priv, err := ed25519.GenerateKey(rand.Reader)
	if err != nil {
		t.Fatal(err)
	}
	root := t.TempDir()
	run := func(b []byte, v, arch string) error {
		return install(root, bytes.NewReader(b), release{Slug: "rally", Version: v}, arch, key)
	}
	first := testGame(t, priv, "1.0.0")
	if run(first, "1.0.0", "arm64") == nil || run(first, "1.0.1", "arm32") == nil {
		t.Fatal("mismatched release")
	}
	if err := run(first, "1.0.0", "arm32"); err != nil {
		t.Fatal(err)
	}
	var list bytes.Buffer
	writeLibrary(&list, root, "arm32", key)
	if !bytes.Equal(list.Bytes(), append([]byte("\x05\x05rallyRally"), bytes.Repeat([]byte{12, 34, 56}, 1600)...)) {
		t.Fatal("cover or label differs")
	}
	latest := testGame(t, priv, "1.2.0")
	for _, at := range []int{16, len(latest) - 1} {
		broken := bytes.Clone(latest)
		broken[at] ^= 1
		if run(broken, "1.2.0", "arm32") == nil {
			t.Fatal("corrupt update accepted")
		}
	}
	m, dir, err := current(root, "rally", "arm32", key)
	if err != nil || m.Version != "1.0.0" {
		t.Fatal("invalid update replaced original")
	}
	if err := run(latest, "1.2.0", "arm32"); err != nil {
		t.Fatal(err)
	}
	if _, err := os.Stat(dir); !os.IsNotExist(err) {
		t.Fatal("old package retained")
	}
	if run(first, "1.0.0", "arm32") == nil || run(latest, "1.2.0", "arm32") == nil {
		t.Fatal("version rollback")
	}
	parent := t.TempDir()
	if err := os.Symlink(root, filepath.Join(parent, "rally")); err != nil {
		t.Fatal(err)
	}
	if err := install(parent, bytes.NewReader(first), release{Slug: "rally", Version: "1.0.0"}, "arm32", key); err == nil {
		t.Fatal("symlink accepted")
	}
}

func TestReleaseTargets(t *testing.T) {
	for _, tt := range []struct {
		target, format string
		ok             bool
	}{
		{"windows", "exe", false}, {"windows", "msi", true}, {"windows", "cti", false}, {"android", "apk", true},
		{"android", "cti", false}, {"virtua-arm32", "cti", true}, {"virtua-arm64", "cti", true}, {"virtua-arm32", "apk", false}, {"macos", "cti", false},
	} {
		if validFormat(tt.target, tt.format) != tt.ok {
			t.Errorf("target %s / %s", tt.target, tt.format)
		}
	}
	if !newer("1.10.0", "1.9.9") || newer("1.02.0", "1.0.0") || newer("0.1.0", "1.0.0") {
		t.Fatal("version check")
	}
}

func TestBuiltHub(t *testing.T) {
	path := os.Getenv("NEOGEO_TEST_CTI")
	if path == "" {
		t.Skip("set NEOGEO_TEST_CTI to verify the packaged updater")
	}
	for _, arch := range []string{"arm32", "arm64"} {
		f, err := os.Open(path)
		if err != nil {
			t.Fatal(err)
		}
		m, _, err := header(f, arch, signingPublic)
		if err != nil || m.Kind != "neogeo" || m.Version != storeVersion {
			t.Fatalf("%s: %v, version %s", arch, err, m.Version)
		}
		for _, e := range m.Files {
			if err = digestOK(f, io.Discard, e); err != nil {
				t.Fatal(err)
			}
		}
		f.Close()
	}
}
