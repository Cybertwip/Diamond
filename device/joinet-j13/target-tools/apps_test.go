// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package main

import (
	"crypto/sha256"
	"encoding/binary"
	"errors"
	"fmt"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"testing/fstest"
)

func TestLauncherMountsRollback(t *testing.T) {
	items := [][2]string{{"scripts", "/pkg"}, {"wrapper", "/exe"}}
	for _, test := range []struct {
		fail, removed string
	}{
		{"bind /pkg", ""},
		{"protect /pkg", "/pkg"},
		{"bind /exe", "/pkg"},
		{"protect /exe", "/exe /pkg"},
		{"", "/exe /pkg"},
	} {
		failure := errors.New("failure")
		var removed []string
		step := func(name string) error {
			if name == test.fail {
				return failure
			}
			return nil
		}
		m := launcherMounts{
			bind:     func(_, path string) error { return step("bind " + path) },
			readOnly: func(path string) error { return step("protect " + path) },
			detach: func(path string) error {
				removed = append(removed, path)
				return nil
			},
		}
		if err := m.apply(items); errors.Is(err, failure) != (test.fail != "") {
			t.Fatalf("%s: %v", test.fail, err)
		}
		if err := m.undo(); err != nil || strings.Join(removed, " ") != test.removed {
			t.Fatalf("%s: removed %v, error %v", test.fail, removed, err)
		}
	}
}

func TestLauncherRollbackMustNotHideDetachFailure(t *testing.T) {
	busy := errors.New("busy")
	var removed []string
	m := launcherMounts{targets: []string{"/pkg", "/exe"}, detach: func(path string) error {
		removed = append(removed, path)
		if path == "/exe" {
			return busy
		}
		return nil
	}}
	if !errors.Is(m.undo(), busy) || strings.Join(removed, " ") != "/exe /pkg" {
		t.Fatal(removed)
	}
}

func writeAppsFile(t *testing.T, root, path string, data []byte, mode os.FileMode) {
	t.Helper()
	name := filepath.Join(root, path)
	if err := os.MkdirAll(filepath.Dir(name), 0700); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(name, data, mode); err != nil {
		t.Fatal(err)
	}
}

func TestAppsOnlyOnMatchingAndUnusedJ13Media(t *testing.T) {
	const version = "Linux version 3.4.0+ test build\n"
	root := fstest.MapFS{
		"proc/cpuinfo":              {Data: []byte("Hardware\t: gs702c\n")},
		"proc/version":              {Data: []byte(version)},
		"etc/j13-version":           {Data: []byte(version)},
		"etc/j13-apps":              {Data: []byte(strings.Repeat("a", 64) + "\n1048576\n")},
		"sys/class/block/actd/dev":  {Data: []byte("93:24\n")},
		"sys/class/block/actd/size": {Data: []byte("13221888\n")},
		"sys/class/block/loop0/dev": {Data: []byte("7:0\n")},
		"proc/self/mountinfo":       {Data: []byte("1 0 0:1 / / rw - rootfs rootfs rw\n")},
	}
	if _, err := appsMediaPin(root); err != nil {
		t.Fatal(err)
	}
	for path, wrong := range map[string]string{
		"proc/cpuinfo":              "Hardware\t: unknown",
		"proc/version":              "Linux version 3.4.0+ other build",
		"etc/j13-apps":              "",
		"sys/class/block/actd/dev":  "93:8",
		"sys/class/block/actd/size": "1",
		"sys/class/block/loop0/dev": "7:1",
		"proc/self/mountinfo":       "2 1 93:24 / /data rw - ext4 /dev/block/actd rw",
	} {
		before := root[path]
		root[path] = &fstest.MapFile{Data: []byte(wrong)}
		if _, err := appsMediaPin(root); err == nil {
			t.Errorf("accepted mismatched %s", path)
		}
		root[path] = before
	}
	root["run/diamond-j13-vault-storage"] = &fstest.MapFile{Data: []byte("actd\n")}
	if _, err := appsMediaPin(root); err == nil {
		t.Fatal("accepted private mount marker without a live mount")
	}
	const vault = "2 1 93:24 / /mnt/private rw,nosuid,nodev,noexec - ext4 /dev/actd rw\n"
	root["proc/self/mountinfo"] = &fstest.MapFile{Data: []byte(vault)}
	if _, err := appsMediaPin(root); err != nil {
		t.Fatal(err)
	}
	delete(root, "etc/j13-apps")
	if pin, err := appsMediaPin(root); err != nil || pin.size != 0 {
		t.Fatalf("board-only boot on private actd: %+v, %v", pin, err)
	}
	delete(root, "run/diamond-j13-vault-storage")
	root["proc/self/mountinfo"] = &fstest.MapFile{Data: []byte("2 1 7:0 / /mnt/other ro - ext4 /dev/loop0 ro")}
	if _, err := appsMediaPin(root); err == nil {
		t.Error("accepted mounted loop0")
	}
}

func TestAppsPinAndReadOnlyOpenWithoutImageScan(t *testing.T) {
	data := make([]byte, appsAlignment)
	digest := fmt.Sprintf("%x", sha256.Sum256(data))
	pin, err := parseAppsPin(digest + "\n1048576\n")
	if err != nil {
		t.Fatal(err)
	}
	for _, invalid := range []string{
		digest + "\n1048576", digest + "\n01048576\n", digest + "\n1052672\n", digest + "\n0\n",
		digest + "\n6769606656\n", strings.ToUpper(digest) + "\n1048576\n", digest + "\n1048576\nextra",
	} {
		if _, err := parseAppsPin(invalid); err == nil {
			t.Errorf("accepted pin %q", invalid)
		}
	}
	root := t.TempDir()
	if _, err := openAppsImage(root, appsPin{}); err != errAppsMissing {
		t.Fatalf("missing installation: %v", err)
	}
	writeAppsFile(t, root, appsFilename, data, 0600)
	if f, err := openAppsImage(root, appsPin{}); err == nil || err == errAppsMissing {
		f.Close()
		t.Fatal("a board-only boot must reject an untagged image")
	}
	f, err := openAppsImage(root, pin)
	if err != nil {
		t.Fatal(err)
	}
	if _, err := f.Write([]byte("x")); err == nil {
		t.Error("opened userdata file writable")
	}
	f.Close()
	// A same-length change is the flash verifier's responsibility. Mounting
	// must neither hash the payload nor advance the file offset.
	data[len(data)-1]++
	writeAppsFile(t, root, appsFilename, data, 0600)
	f, err = openAppsImage(root, pin)
	if err != nil {
		t.Fatal(err)
	}
	if offset, err := f.Seek(0, 1); err != nil || offset != 0 {
		t.Error("read image payload during boot")
	}
	f.Close()
	writeAppsFile(t, root, appsFilename, data[:2048], 0600)
	if _, err := openAppsImage(root, pin); err == nil {
		t.Error("accepted truncated image")
	}
}

func TestUpdatedAppsExtent(t *testing.T) {
	root := t.TempDir()
	image := make([]byte, 2*appsAlignment)
	copy(image, "DMAPP003")
	image[8] = 32
	binary.LittleEndian.PutUint64(image[9:], 1<<56)
	binary.LittleEndian.PutUint32(image[1028:], 256)
	image[1048], image[1080], image[1081], image[1120] = 2, 0x53, 0xef, 0x42
	copy(image[1144:], "DIAMOND_APPS")
	writeAppsFile(t, root, appsFilename, image, 0600)
	for _, original := range []int64{0, appsAlignment, 2 * appsAlignment, 3 * appsAlignment} {
		f, err := openAppsImage(root, appsPin{size: original})
		if err != nil {
			t.Fatal(err)
		}
		if off, err := f.Seek(0, 1); err != nil || off != 0 {
			t.Fatal("header inspection moved loop descriptor")
		}
		f.Close()
	}
	for offset, bad := range map[int]byte{0: 0, 7: '2', 8: 64, 16: 0, 1029: 2, 1080: 0, 1120: 0xc2, 1144: 0} {
		save := image[offset]
		image[offset] = bad
		writeAppsFile(t, root, appsFilename, image, 0600)
		for _, pin := range []appsPin{{}, {size: appsAlignment}} {
			if f, err := openAppsImage(root, pin); err == nil {
				f.Close()
				t.Errorf("accepted corrupted apps field at byte %d with pin %+v", offset, pin)
			}
		}
		image[offset] = save
	}
	copy(image[512:], "DMPEND03")
	for _, magic := range []string{"DMAPP003", "\x00\x00\x00\x00\x00\x00\x00\x00"} {
		copy(image, magic)
		writeAppsFile(t, root, appsFilename, image, 0600)
		for _, pin := range []appsPin{{}, {size: int64(len(image))}} {
			if f, err := openAppsImage(root, pin); err == nil {
				f.Close()
				t.Error("accepted an interrupted update")
			}
		}
	}
}

func TestAppsRequirePrivateInstallation(t *testing.T) {
	root := t.TempDir()
	writeAppsFile(t, root, appsFilename, make([]byte, appsAlignment), 0600)
	image := filepath.Join(root, appsFilename)
	dir := filepath.Dir(image)
	reject := func() {
		t.Helper()
		if f, err := openAppsImage(root, appsPin{size: appsAlignment}); err == nil {
			f.Close()
			t.Fatal("accepted a shared apps path")
		}
	}
	if err := os.Chmod(dir, 0777); err != nil {
		t.Fatal(err)
	}
	reject()
	if err := os.Chmod(dir, 0700); err != nil {
		t.Fatal(err)
	}
	if err := os.Chmod(image, 0666); err != nil {
		t.Fatal(err)
	}
	reject()
	if err := os.Chmod(image, 0600); err != nil {
		t.Fatal(err)
	}
	if err := os.Link(image, filepath.Join(root, "other")); err != nil {
		t.Fatal(err)
	}
	reject()
}

func TestAppsRejectLinksAtEveryLevel(t *testing.T) {
	root := t.TempDir()
	other := t.TempDir()
	writeAppsFile(t, other, "img", make([]byte, 4096), 0600)
	if err := os.Symlink(other, filepath.Join(root, "linked")); err != nil {
		t.Fatal(err)
	}
	if err := os.Symlink(filepath.Join(other, "img"), filepath.Join(root, "img")); err != nil {
		t.Fatal(err)
	}
	for _, name := range []string{"linked/img", "img", "../img", "/img"} {
		if _, err := plainEntry(root, name, false); err == nil {
			t.Errorf("accepted %q", name)
		}
	}
}

func TestAppsRelease(t *testing.T) {
	root := t.TempDir()
	id := strings.Repeat("a", 64)
	writeAppsFile(t, root, "etc/diamond-apps-board", []byte("diamond-tablet\narm\n"), 0644)
	writeAppsFile(t, root, "etc/diamond-apps-release", []byte(id+"\n"), 0644)
	writeAppsFile(t, root, "etc/diamond-apps.sha256", []byte("fixture\n"), 0644)
	writeAppsFile(t, root, appsRuntime+"/usr/bin/Xvfb", []byte("fixture"), 0755)
	h := make([]byte, 52)
	copy(h, "\x7fELF\x01\x01\x01")
	h[16], h[18] = 2, 40
	writeAppsFile(t, root, appsSupervisor, h, 0755)
	if got, err := appsRelease(root); err != nil || got != id {
		t.Fatalf("unexpected release ID %q, %v", got, err)
	}
	for name, replacement := range map[string]string{
		"etc/diamond-apps-board":   "diamond-tablet\narm64\n",
		"etc/diamond-apps-release": strings.Repeat("B", 64) + "\n",
		appsSupervisor:             "wrong ELF type",
	} {
		before, err := os.ReadFile(filepath.Join(root, name))
		if err != nil {
			t.Fatal(err)
		}
		writeAppsFile(t, root, name, []byte(replacement), 0644)
		if _, err := appsRelease(root); err == nil {
			t.Errorf("accepted invalid %s", name)
		}
		writeAppsFile(t, root, name, before, 0644)
	}
	for _, extra := range []string{"etc/diamond-apps-kernel", "opt/diamond/bin/dashboard", "opt/diamond/bin/diamond-target"} {
		writeAppsFile(t, root, extra, []byte("board-specific"), 0644)
		if _, err := appsRelease(root); err == nil {
			t.Errorf("accepted board-specific %s", extra)
		}
		if err := os.Remove(filepath.Join(root, extra)); err != nil {
			t.Fatal(err)
		}
	}
	writeAppsFile(t, root, "etc/diamond-apps-board", []byte("joinet-j13\narm\n"), 0644)
	if _, err := appsRelease(root); err == nil {
		t.Error("accepted old J13 apps marker")
	}
}
