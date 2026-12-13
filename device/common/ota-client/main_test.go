// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package main

import (
	"bytes"
	"context"
	"crypto/ed25519"
	"crypto/sha256"
	"crypto/x509"
	"encoding/binary"
	"encoding/hex"
	"encoding/json"
	"encoding/pem"
	"fmt"
	"io"
	"net/http"
	"os"
	"path/filepath"
	"strconv"
	"strings"
	"testing"
)

// An in-memory HTTP transport keeps every request offline, including redirects.
type fixture struct {
	client
	t        *testing.T
	private  ed25519.PrivateKey
	o        offer
	files    map[string][]byte
	calls    map[string]int
	output   bytes.Buffer
	redirect bool
}

func newFixture(t *testing.T, board, arch string) *fixture {
	t.Helper()
	f := &fixture{t: t, files: map[string][]byte{}, calls: map[string]int{}}
	target, err := boardTarget(board, arch)
	if err != nil {
		t.Fatal(err)
	}
	key, private, err := ed25519.GenerateKey(nil)
	if err != nil {
		t.Fatal(err)
	}
	f.private = private
	f.client = client{target: target, http: &http.Client{Transport: f, CheckRedirect: noRedirect}, key: key, progress: &f.output}
	return f
}

func (f *fixture) RoundTrip(r *http.Request) (*http.Response, error) {
	if r.Method != "GET" || !strings.HasPrefix(r.URL.String(), api+"/") {
		f.t.Fatalf("unexpected request %v", r.URL)
	}
	path := strings.TrimPrefix(r.URL.String(), api)
	f.calls[path]++
	status := 200
	data, ok := f.files[path]
	query := "/updates?board=" + f.board + "&arch=" + f.arch
	if path == query || path == query+"&components=1" {
		data, _ = json.Marshal(f.o)
	} else if !ok {
		status = 404
	}
	headers := http.Header{}
	if f.redirect {
		headers.Set("Location", "https://example.invalid/other")
		status = 302
	} else if h := r.Header.Get("Range"); h != "" && status == 200 {
		var last int
		if _, err := fmt.Sscanf(h, "bytes=0-%d", &last); err != nil || !strings.HasSuffix(path, "update.ctw") || last >= len(data) {
			f.t.Fatalf("bad header range %q", h)
		}
		headers.Set("Content-Range", fmt.Sprintf("bytes 0-%d/%d", last, len(data)))
		data = data[:last+1]
		status = 206
	}
	return &http.Response{Request: r, Header: headers, StatusCode: status, ContentLength: int64(len(data)), Body: io.NopCloser(bytes.NewReader(data))}, nil
}

func appData(n int, bits byte, version uint64) []byte {
	data := make([]byte, n)
	copy(data, "DMAPP003")
	data[8] = bits
	binary.LittleEndian.PutUint64(data[9:], version)
	return data
}

func (f *fixture) sign(kind byte, version uint64, data []byte) string {
	img := &image{strconv.FormatUint(version, 10), int64(len(data)), fmt.Sprintf("%x", sha256.Sum256(data))}
	header := make([]byte, 64)
	copy(header, "DMCTW003")
	header[8], header[9] = kind, f.bits
	path := img.path("apps.ctw")
	if kind == boot {
		f.o.Boot = img
		path = img.path("update.ctw")
		binary.LittleEndian.PutUint16(header[10:], f.id)
	} else {
		f.o.Apps = img
	}
	le := binary.LittleEndian
	le.PutUint64(header[12:], version)
	le.PutUint64(header[20:], uint64(len(data)))
	le.PutUint32(header[28:], blockSize)
	digest := sha256.Sum256(data)
	copy(header[32:], digest[:])
	for at := 0; at < len(data); at += blockSize {
		part := data[at:min(at+blockSize, len(data))]
		h := sha256.Sum256(part)
		header = append(header, h[:]...)
		if kind == apps {
			tag := make([]byte, 17)
			copy(tag, "DMBLK003")
			tag[8] = f.bits
			le.PutUint64(tag[9:], 1) // Unchanged parts can come from earlier releases.
			f.files[img.path(hex.EncodeToString(h[:])+".ctw")] = append(tag, part...)
		}
	}
	result := append(header, ed25519.Sign(f.private, header)...)
	if kind == boot {
		result = append(result, data...)
	}
	f.files[path] = result
	return path
}

func testDir(t *testing.T) *os.File {
	t.Helper()
	d, err := openDir(t.TempDir())
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { d.Close() })
	return d
}

func TestReleaseKey(t *testing.T) {
	data, err := os.ReadFile("../../j36-ultra/resources/update-public.pem")
	if err != nil {
		t.Fatal(err)
	}
	der, _ := pem.Decode(data)
	key, err := x509.ParsePKIXPublicKey(der.Bytes)
	if err != nil || hex.EncodeToString(key.(ed25519.PublicKey)) != releaseKey {
		t.Fatal("client update key differs from boot verifier")
	}
}

func TestCheckAndDeltaStage(t *testing.T) {
	f := newFixture(t, "alcatel-pixi7", "arm64")
	ctx := context.Background()
	const version uint64 = 18446744073709551614
	app := appData(5*blockSize+37, 64, version)
	app[blockSize] = 1
	app[3*blockSize], app[4*blockSize] = 2, 2
	index := f.sign(apps, version, app)
	firmware := f.sign(boot, 5, []byte("ANDROID!release"))
	local := installed{version - 1, 4}
	if err := f.check(ctx, local); err != nil {
		t.Fatal(err)
	}
	encoded, _ := json.Marshal(f.o)
	if f.output.String() != string(encoded)+"\n" || len(f.calls) != 3 {
		t.Fatalf("unexpected check %q %v", f.output.String(), f.calls)
	}
	o, err := f.confirm(ctx, local, string(encoded))
	if err != nil {
		t.Fatal(err)
	}
	root := testDir(t)
	current, err := os.CreateTemp(t.TempDir(), "installed")
	if err != nil {
		t.Fatal(err)
	}
	defer current.Close()
	if _, err := current.WriteAt(app[blockSize:2*blockSize], blockSize); err != nil {
		t.Fatal(err)
	}
	if err := f.stage(ctx, root, o, current, local); err != nil {
		t.Fatal(err)
	}
	published := filepath.Join(root.Name(), "update")
	entries, err := os.ReadDir(published)
	if err != nil || len(entries) != 5 {
		t.Fatalf("unexpected media files: %v %v", entries, err)
	}
	for _, path := range []string{index, firmware} {
		got, err := os.ReadFile(filepath.Join(published, filepath.Base(path)))
		if err != nil || !bytes.Equal(got, f.files[path]) {
			t.Fatalf("wrong %s", path)
		}
	}
	for i, want := range []int{1, 0, 0, 1, 1, 0} {
		hash := sha256.Sum256(app[i*blockSize : min((i+1)*blockSize, len(app))])
		path := o.Apps.path(hex.EncodeToString(hash[:]) + ".ctw")
		if f.calls[path] != want {
			t.Errorf("block %d downloaded %d times", i, f.calls[path])
		}
	}
	if !strings.Contains(f.output.String(), "Update ready for restart") {
		t.Fatal(f.output.String())
	}
}

func TestOfferFilteringAndConfirmation(t *testing.T) {
	f := newFixture(t, "j36-ultra", "arm")
	ctx := context.Background()
	f.sign(boot, 2, []byte("ANDROID!boot"))
	f.sign(apps, 4, appData(1234, 32, 4))
	if err := f.check(ctx, installed{4, 3}); err != nil {
		t.Fatal(err)
	}
	if f.output.String() != "{\"apps\":null,\"boot\":null}\n" || len(f.calls) != 1 {
		t.Fatal(f.output.String(), f.calls)
	}
	original, _ := json.Marshal(f.o)
	if _, err := f.confirm(ctx, installed{4, 1}, string(original)); err == nil {
		t.Error("accepted stale apps")
	}
	f.sign(boot, 3, []byte("ANDROID!changed"))
	if _, err := f.confirm(ctx, installed{1, 1}, string(original)); err == nil {
		t.Error("accepted changed release")
	}
	f.redirect = true
	if err := f.check(ctx, installed{}); err == nil {
		t.Error("followed redirect")
	}
}

func TestJ36AppsLimitedByInstalledLoop(t *testing.T) {
	root := t.TempDir()
	marker := filepath.Join(root, "diamond-apps-device")
	slot := filepath.Join(root, "loop12")
	if err := os.Mkdir(slot, 0700); err != nil {
		t.Fatal(err)
	}
	write := func(path, value string) {
		t.Helper()
		if err := os.WriteFile(path, []byte(value), 0600); err != nil {
			t.Fatal(err)
		}
	}
	const stock, expanded = 1200 << 20, 1712 << 20
	f := newFixture(t, "j36-ultra", "arm")
	const query = "/updates?board=j36-ultra&arch=arm"
	f.componentDir = filepath.Join(root, ".diamond-ctw")
	if path, limit := f.feedRequest(marker, root); path != query+"&components=1" || limit != stock {
		t.Fatal("unknown installation should allow only stock-sized updates")
	}
	write(marker, "/dev/loop12")
	size := filepath.Join(slot, "size")
	for _, sectors := range []string{"", "2457600", "3506175", "3506177", "4194304", "3506176 bytes"} {
		write(size, sectors+"\n")
		if j36AppsCapacity(marker, root) != stock {
			t.Fatalf("accepted unexpected capacity %q", sectors)
		}
	}
	write(size, fmt.Sprintf("%d\n", expanded/512))
	if path, limit := f.feedRequest(marker, root); path != query+"&components=1&appsMiB=1712" || limit != expanded {
		t.Fatal("incorrect expanded apps boundary")
	}
	f.componentDir = ""
	if path, _ := f.feedRequest(marker, root); path != query {
		t.Fatal("legacy verifier requested an expanded offer")
	}
	for _, device := range []string{"loop12", "/dev/mmcblk0", "/dev/loop0/../loop12", "/dev/loop12\nextra"} {
		write(marker, device)
		if j36AppsCapacity(marker, root) != stock {
			t.Fatalf("accepted unexpected device %q", device)
		}
	}
}

func TestJ36RejectsOversizeOffersBeforeDownload(t *testing.T) {
	for _, board := range []string{"alcatel-pixi7", "joinet-j13", "j36-ultra"} {
		f := newFixture(t, board, "arm")
		f.sign(apps, 3, appData(2048, 32, 3))
		f.o.Apps.Bytes = (1712 << 20) + 1
		_, err := f.latest(context.Background(), installed{})
		if (err != nil) != (board == "j36-ultra") || len(f.calls) != 1 {
			t.Fatalf("unexpected offer result for %s: %v, requests %v", board, err, f.calls)
		}
	}
}

func TestFullDownloadAndEmptyUpdateDirectory(t *testing.T) {
	f := newFixture(t, "j36-ultra", "arm")
	app := appData(blockSize+513, 32, 8)
	app[blockSize] = 42
	f.sign(apps, 8, app)
	root := testDir(t)
	path := filepath.Join(root.Name(), "update")
	if err := os.Mkdir(path, 0700); err != nil {
		t.Fatal(err)
	}
	if err := f.stage(context.Background(), root, f.o, nil, installed{}); err != nil {
		t.Fatal(err)
	}
	for _, block := range [][]byte{app[:blockSize], app[blockSize:]} {
		name := fmt.Sprintf("%x.ctw", sha256.Sum256(block))
		got, err := os.ReadFile(filepath.Join(path, name))
		if err != nil || !bytes.Equal(got, f.files[f.o.Apps.path(name)]) {
			t.Fatalf("missing or damaged block %s", name)
		}
	}
}

func TestInvalidOffer(t *testing.T) {
	for _, pair := range [][2]string{{"joinet-j13", "arm64"}, {"j36-ultra", "arm64"}, {"bad", "arm"}, {"alcatel-pixi7", "arm&x"}} {
		if _, err := boardTarget(pair[0], pair[1]); err == nil {
			t.Fatal(pair)
		}
	}
	f := newFixture(t, "alcatel-pixi7", "arm")
	f.sign(apps, 1, appData(1024, 32, 1))
	valid, _ := json.Marshal(f.o)
	for _, bad := range []string{"null", "{}", string(valid) + "{}", strings.Repeat("x", maxJSON+1),
		strings.Replace(string(valid), f.o.Apps.SHA256, "../file", 1),
		strings.Replace(string(valid), "1024", "2147483649", 1),
		strings.Replace(string(valid), `"1"`, `"18446744073709551616"`, 1),
		strings.Replace(string(valid), `"1"`, `"01"`, 1),
		strings.Replace(string(valid), `"1"`, "1", 1)} {
		if _, err := decodeOffer([]byte(bad)); err == nil {
			t.Fatal(bad)
		}
	}
}

func TestRefuseSignedWrongTargetAndCorruption(t *testing.T) {
	for _, what := range []string{"board", "arch", "length", "role", "version", "signature", "boot bytes", "block bytes", "future part", "extra part bytes", "bad tag", "pending", "stock"} {
		t.Run(what, func(t *testing.T) {
			board := "alcatel-pixi7"
			if what == "stock" {
				board = "joinet-j13"
			}
			f := newFixture(t, board, "arm")
			app := appData(2048, 32, 3)
			if what == "bad tag" {
				app[8] = 64
			}
			if what == "pending" {
				copy(app[512:], "DMPEND03")
			}
			f.sign(apps, 3, app)
			path := f.sign(boot, 4, []byte("ANDROID!signed"))
			bootData := f.files[path]
			part := f.o.Apps.path(f.o.Apps.SHA256 + ".ctw")
			switch what {
			case "board", "arch", "length", "role", "version":
				off := map[string]int{"board": 10, "arch": 9, "length": 20, "role": 8, "version": 12}[what]
				bootData[off]++
				copy(bootData[96:], ed25519.Sign(f.private, bootData[:96]))
			case "signature":
				bootData[100] ^= 1
			case "boot bytes":
				bootData[len(bootData)-1] ^= 1
			case "block bytes":
				f.files[part][63] ^= 1
			case "future part":
				f.files[part][9] = 4
			case "extra part bytes":
				f.files[part] = append(f.files[part], 1)
			case "stock":
				f.files[f.o.Boot.path("stock-boot.img")] = []byte("wrong factory image")
			}
			root := testDir(t)
			if err := f.stage(context.Background(), root, f.o, nil, installed{}); err == nil {
				t.Error("accepted damaged release")
			}
			if files, err := os.ReadDir(root.Name()); err != nil || len(files) != 0 {
				t.Fatalf("incomplete staging: %v %v", files, err)
			}
		})
	}
}

func TestUnrelatedUpdatesAndSymlinksAreUntouched(t *testing.T) {
	f := newFixture(t, "j36-ultra", "arm")
	f.sign(apps, 3, appData(2048, 32, 3))
	root := testDir(t)
	path := filepath.Join(root.Name(), "update")
	user := t.TempDir()
	if err := os.Symlink(user, path); err != nil {
		t.Fatal(err)
	}
	if err := f.stage(context.Background(), root, f.o, nil, installed{}); err == nil {
		t.Fatal("followed symlink")
	}
	if err := os.Remove(path); err != nil {
		t.Fatal(err)
	}
	if err := os.Mkdir(path, 0700); err != nil {
		t.Fatal(err)
	}
	file := filepath.Join(path, "user.ctw")
	if err := os.WriteFile(file, []byte("original"), 0600); err != nil {
		t.Fatal(err)
	}
	if err := f.stage(context.Background(), root, f.o, nil, installed{}); err == nil {
		t.Fatal("overwrote other update")
	}
	if data, _ := os.ReadFile(file); string(data) != "original" || len(f.calls) != 0 {
		t.Fatal("modified unrelated files")
	}
}

func TestMediaAndResolver(t *testing.T) {
	info := `31 25 8:1 / /storage/USB\040Drive rw,nosuid,nodev,noexec - vfat /dev/sda1 rw`
	if !updateMount(info, "/storage/USB Drive", "8:1") {
		t.Fatal("did not find writable mount")
	}
	for _, line := range []string{strings.Replace(info, "rw,", "ro,", 1), strings.Replace(info, "8:1", "8:2", 1), strings.Replace(info, "/ /storage", "/folder /storage", 1)} {
		if updateMount(line, "/storage/USB Drive", "8:1") {
			t.Fatal(line)
		}
	}
	if !removable("/sys/devices/foo/usb2/host9/block/sda/sda1") || removable("/sys/devices/virtual/block/loop0") {
		t.Fatal("wrong media type")
	}
	if runtimeResolver("nameserver 192.0.2.1\n") == nil || runtimeResolver("nameserver example.invalid\n") != nil {
		t.Fatal("incorrect DNS configuration")
	}
}
