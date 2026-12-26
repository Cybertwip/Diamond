// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package main

import (
	"crypto/sha256"
	"encoding/hex"
	"fmt"
	"io"
	"io/fs"
	"os"
	"path/filepath"
	"strings"
	"syscall"
	"time"
)

const (
	appsRelease  = "etc/diamond-apps-release"
	appsManifest = "etc/diamond-apps.sha256"
	appsBoard    = "etc/diamond-apps-board"
	appsKernel   = "etc/diamond-apps-kernel"
	appsLinks    = "etc/diamond-apps.links"
	appsContent  = "etc/diamond-component-content"
	appsTree     = "opt/diamond"
	appsRuntime  = "opt/diamond/runtime"
)

func appsHex(s string) bool {
	if len(s) != 64 {
		return false
	}
	for _, b := range []byte(s) {
		if !('0' <= b && b <= '9' || 'a' <= b && b <= 'f') {
			return false
		}
	}
	return true
}

func appsPrintable(s string) bool {
	if s == "" {
		return false
	}
	for _, b := range []byte(s) {
		if b < 32 || b > 126 || b == '\\' {
			return false
		}
	}
	return true
}

func appsRelative(s string) bool {
	if !appsPrintable(s) {
		return false
	}
	for _, part := range strings.Split(s, "/") {
		if part == "" || part == "." || part == ".." {
			return false
		}
	}
	return true
}

func appsMetadata(s string) bool {
	return s == appsRelease || s == appsBoard || s == appsKernel || s == appsLinks || s == appsContent
}

func appsIndependent(info fs.FileInfo) bool {
	st, ok := info.Sys().(*syscall.Stat_t)
	return ok && info.Mode().IsRegular() && st.Nlink == 1
}

func appsPlainDir(path string) error {
	info, err := os.Lstat(path)
	if err != nil {
		return err
	}
	if !info.IsDir() {
		return fmt.Errorf("missing or linked release directory: %s", path)
	}
	return nil
}

func appsReadMetadata(root, name string, limit int64) ([]byte, error) {
	path := filepath.Join(root, name)
	info, err := os.Lstat(path)
	if err != nil {
		return nil, err
	}
	if !appsIndependent(info) {
		return nil, fmt.Errorf("Apps release metadata contains a link or special file: %s", name)
	}
	if info.Size() < 0 || info.Size() > limit {
		return nil, fmt.Errorf("Apps metadata size is invalid: %s", name)
	}
	f, err := os.Open(path)
	if err != nil {
		return nil, err
	}
	defer f.Close()
	b, err := io.ReadAll(io.LimitReader(f, limit+1))
	if err != nil {
		return nil, err
	}
	if int64(len(b)) > limit || int64(len(b)) != info.Size() {
		return nil, fmt.Errorf("Apps metadata size changed: %s", name)
	}
	return b, nil
}

func appsLines(b []byte) []string {
	return strings.Split(strings.TrimSuffix(string(b), "\n"), "\n")
}

func appsChild(root, name string) bool {
	rel, err := filepath.Rel(root, name)
	return err == nil && rel != "." && rel != ".." && !strings.HasPrefix(rel, ".."+string(os.PathSeparator))
}

// verifyAppsTree is called only on the staged, read-only ext4 mount before it
// becomes executable by the dashboard. It validates the exact boot-pinned
// inventory and hashes every regular file. No cache, skipped file, trust-on-
// first-use, or write to the image is used. One native traversal replaces the
// per-link subprocesses and repeated shell walks on the single-core ARM port.
func verifyAppsTree(root, release, pinned string, out io.Writer) error {
	start := time.Now()
	if !filepath.IsAbs(root) || !appsHex(release) || !appsHex(pinned) {
		return fmt.Errorf("invalid apps verification arguments")
	}
	for _, dir := range []string{"", "etc", "opt", appsTree} {
		if err := appsPlainDir(filepath.Join(root, dir)); err != nil {
			return err
		}
	}
	root, err := filepath.EvalSymlinks(root)
	if err != nil {
		return err
	}
	manifest, err := appsReadMetadata(root, appsManifest, 16*1024*1024)
	if err != nil {
		return err
	}
	if len(manifest) == 0 || fmt.Sprintf("%x", sha256.Sum256(manifest)) != pinned {
		return fmt.Errorf("Apps manifest hash differs from the value pinned in this boot image")
	}
	expected := make(map[string][32]byte)
	for _, row := range appsLines(manifest) {
		if len(row) < 67 || row[64:66] != "  " || !appsHex(row[:64]) {
			return fmt.Errorf("Apps manifest has an invalid row")
		}
		name := row[66:]
		if !appsRelative(name) || !(appsMetadata(name) || strings.HasPrefix(name, appsTree+"/")) {
			return fmt.Errorf("Apps manifest has an invalid, escaping or duplicate path")
		}
		if _, exists := expected[name]; exists {
			return fmt.Errorf("Apps manifest has an invalid, escaping or duplicate path")
		}
		var digest [32]byte
		if _, err := hex.Decode(digest[:], []byte(row[:64])); err != nil {
			return err
		}
		expected[name] = digest
	}
	releaseData, err := appsReadMetadata(root, appsRelease, 65)
	if err != nil {
		return err
	}
	if string(releaseData) != release && string(releaseData) != release+"\n" {
		return fmt.Errorf("Apps release marker does not match this boot image")
	}
	expectedLinks := make(map[string]string)
	// The optional link inventory itself must be a boot-pinned regular file.
	if _, err := os.Lstat(filepath.Join(root, appsLinks)); err == nil {
		data, err := appsReadMetadata(root, appsLinks, 4*1024*1024)
		if err != nil {
			return err
		}
		digest, ok := expected[appsLinks]
		if !ok || sha256.Sum256(data) != digest {
			return fmt.Errorf("Apps link inventory hash is not the boot-pinned inventory")
		}
		if len(data) != 0 {
			for _, row := range appsLines(data) {
				name, target, ok := strings.Cut(row, "\t")
				if !ok || !appsRelative(name) || !strings.HasPrefix(name, appsRuntime+"/") || !appsPrintable(target) || filepath.IsAbs(target) {
					return fmt.Errorf("Apps link inventory contains an unsupported path or target")
				}
				if _, exists := expectedLinks[name]; exists {
					return fmt.Errorf("duplicate link in Apps inventory")
				}
				expectedLinks[name] = target
			}
		}
	} else if !os.IsNotExist(err) {
		return err
	}

	// Reuse one bounded buffer and hash object for all files, including large
	// libraries. Keeping this serial avoids saturating the tablet's eMMC queue.
	buffer := make([]byte, 256*1024)
	hasher := sha256.New()
	var count, linkCount int
	var total int64
	verifyRegular := func(name string, info fs.FileInfo) error {
		if !appsIndependent(info) {
			return fmt.Errorf("Apps tree contains a hard link or special file: %s", name)
		}
		digest, ok := expected[name]
		if !ok {
			return fmt.Errorf("Apps manifest does not cover exactly the regular apps files: %s", name)
		}
		file, err := os.Open(filepath.Join(root, name))
		if err != nil {
			return err
		}
		hasher.Reset()
		n, copyErr := io.CopyBuffer(hasher, struct{ io.Reader }{file}, buffer)
		closeErr := file.Close()
		if copyErr != nil {
			return copyErr
		}
		if closeErr != nil {
			return closeErr
		}
		var actual [32]byte
		copy(actual[:], hasher.Sum(nil))
		if n != info.Size() || actual != digest {
			return fmt.Errorf("Apps file checksum verification failed: %s", name)
		}
		delete(expected, name)
		count++
		total += n
		return nil
	}
	for _, name := range []string{appsRelease, appsBoard, appsKernel, appsLinks, appsContent} {
		info, err := os.Lstat(filepath.Join(root, name))
		if (name == appsLinks || name == appsContent) && os.IsNotExist(err) {
			continue
		}
		if err != nil {
			return err
		}
		if err := verifyRegular(name, info); err != nil {
			return err
		}
	}
	runtimeRoot := filepath.Join(root, appsRuntime)
	err = filepath.WalkDir(filepath.Join(root, appsTree), func(path string, entry fs.DirEntry, err error) error {
		if err != nil {
			return err
		}
		name, err := filepath.Rel(root, path)
		if err != nil {
			return err
		}
		if !appsRelative(name) {
			return fmt.Errorf("Apps tree contains an unsupported filename")
		}
		if entry.IsDir() {
			return nil
		}
		info, err := entry.Info()
		if err != nil {
			return err
		}
		if info.Mode()&os.ModeSymlink == 0 {
			return verifyRegular(name, info)
		}
		target, err := os.Readlink(path)
		if err != nil {
			return err
		}
		want, ok := expectedLinks[name]
		if !ok || want != target || !strings.HasPrefix(name, appsRuntime+"/") || !appsPrintable(target) || filepath.IsAbs(target) {
			return fmt.Errorf("Apps tree contains an unsupported link: %s", name)
		}
		if !appsChild(runtimeRoot, filepath.Join(filepath.Dir(path), target)) {
			return fmt.Errorf("Apps tree contains an escaping link: %s", name)
		}
		resolved, err := filepath.EvalSymlinks(path)
		if err != nil || !appsChild(runtimeRoot, resolved) {
			return fmt.Errorf("Apps tree contains an escaping, dangling or unsupported link: %s", name)
		}
		delete(expectedLinks, name)
		linkCount++
		return nil
	})
	if err != nil {
		return err
	}
	if len(expected) != 0 {
		return fmt.Errorf("Apps manifest does not cover exactly the regular apps files: %d missing", len(expected))
	}
	if len(expectedLinks) != 0 {
		return fmt.Errorf("Apps links differ from the exact boot-pinned link inventory: %d missing", len(expectedLinks))
	}
	for _, name := range []string{"dashboard", "diamond-target"} {
		info, err := os.Lstat(filepath.Join(root, appsTree, "bin", name))
		if err != nil || !appsIndependent(info) || info.Mode().Perm()&0111 == 0 {
			return fmt.Errorf("Apps release has no executable %s", name)
		}
	}
	_, err = fmt.Fprintf(out, "Apps verification: %d files, %d links, %d bytes, %.3fs (complete SHA-256 verification)\n", count, linkCount, total, time.Since(start).Seconds())
	return err
}
