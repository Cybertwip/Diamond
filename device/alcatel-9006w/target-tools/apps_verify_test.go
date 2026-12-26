// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package main

import (
	"crypto/sha256"
	"fmt"
	"io"
	"io/fs"
	"os"
	"path/filepath"
	"strings"
	"testing"
)

func writeAppsFixture(t *testing.T, root, name, data string) {
	t.Helper()
	p := filepath.Join(root, name)
	if err := os.MkdirAll(filepath.Dir(p), 0755); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(p, []byte(data), 0755); err != nil {
		t.Fatal(err)
	}
}

func makeAppsFixture(t *testing.T) (root, release string) {
	t.Helper()
	root = t.TempDir()
	release = strings.Repeat("a", 64)
	writeAppsFixture(t, root, appsRelease, release+"\n")
	writeAppsFixture(t, root, appsBoard, "alcatel-pixi7\n")
	writeAppsFixture(t, root, appsKernel, strings.Repeat("b", 64)+"\n")
	writeAppsFixture(t, root, appsTree+"/bin/dashboard", "dashboard")
	writeAppsFixture(t, root, appsTree+"/bin/diamond-target", "helper")
	writeAppsFixture(t, root, appsRuntime+"/usr/lib/lib example.so.1", "library")
	return root, release
}

func pinAppsFixture(t *testing.T, root string) string {
	t.Helper()
	var rows strings.Builder
	if err := filepath.WalkDir(root, func(path string, entry fs.DirEntry, err error) error {
		if err != nil {
			return err
		}
		name, err := filepath.Rel(root, path)
		if err != nil {
			return err
		}
		if entry.IsDir() || entry.Type() != 0 || name == appsManifest {
			return nil
		}
		b, err := os.ReadFile(path)
		if err != nil {
			return err
		}
		fmt.Fprintf(&rows, "%x  %s\n", sha256.Sum256(b), name)
		return nil
	}); err != nil {
		t.Fatal(err)
	}
	writeAppsFixture(t, root, appsManifest, rows.String())
	return fmt.Sprintf("%x", sha256.Sum256([]byte(rows.String())))
}

func TestAppsContentPinned(t *testing.T) {
	root, release := makeAppsFixture(t)
	writeAppsFixture(t, root, appsContent, "books "+strings.Repeat("a", 64)+"\n")
	pin := pinAppsFixture(t, root)
	if err := verifyAppsTree(root, release, pin, io.Discard); err != nil {
		t.Fatal(err)
	}
	writeAppsFixture(t, root, appsContent, "books "+strings.Repeat("b", 64)+"\n")
	if err := verifyAppsTree(root, release, pin, io.Discard); err == nil {
		t.Fatal("modified component inventory accepted")
	}
}

func TestAppsNativeVerification(t *testing.T) {
	for _, kind := range []string{"valid", "valid-links", "modified", "extra", "missing", "bad-manifest", "wrong-release", "unlisted-link", "escaping-link", "dangling-link", "hardlink", "nonexec", "omitted-metadata", "empty-links", "linked-root"} {
		t.Run(kind, func(t *testing.T) {
			root, release := makeAppsFixture(t)
			library := appsRuntime + "/usr/lib/lib example.so.1"
			alias := appsRuntime + "/usr/lib/lib example.so"
			if kind == "valid-links" || kind == "escaping-link" || kind == "dangling-link" {
				target := "lib example.so.1"
				if kind == "escaping-link" {
					target = "../../../../bin/dashboard"
				}
				if kind == "dangling-link" {
					target = "missing.so"
				}
				if err := os.Symlink(target, filepath.Join(root, alias)); err != nil {
					t.Fatal(err)
				}
				writeAppsFixture(t, root, appsLinks, alias+"\t"+target+"\n")
			}
			if kind == "empty-links" {
				writeAppsFixture(t, root, appsLinks, "")
			}
			pin := pinAppsFixture(t, root)
			switch kind {
			case "modified":
				writeAppsFixture(t, root, library, "changed")
			case "extra":
				writeAppsFixture(t, root, appsTree+"/extra", "extra")
			case "missing":
				if err := os.Remove(filepath.Join(root, library)); err != nil {
					t.Fatal(err)
				}
			case "bad-manifest":
				pin = strings.Repeat("c", 64)
			case "wrong-release":
				release = strings.Repeat("c", 64)
			case "unlisted-link":
				if err := os.Symlink("lib example.so.1", filepath.Join(root, alias)); err != nil {
					t.Fatal(err)
				}
			case "hardlink":
				if err := os.Link(filepath.Join(root, library), filepath.Join(root, alias)); err != nil {
					t.Fatal(err)
				}
				pin = pinAppsFixture(t, root)
			case "nonexec":
				if err := os.Chmod(filepath.Join(root, appsTree, "bin/dashboard"), 0644); err != nil {
					t.Fatal(err)
				}
			case "omitted-metadata":
				if err := os.Remove(filepath.Join(root, appsKernel)); err != nil {
					t.Fatal(err)
				}
				pin = pinAppsFixture(t, root)
			case "linked-root":
				p := filepath.Join(t.TempDir(), "root")
				if err := os.Symlink(root, p); err != nil {
					t.Fatal(err)
				}
				root = p
			}
			err := verifyAppsTree(root, release, pin, io.Discard)
			success := kind == "valid" || kind == "valid-links" || kind == "empty-links"
			if (err == nil) != success {
				t.Fatalf("success=%v, error=%v", success, err)
			}
		})
	}
}
