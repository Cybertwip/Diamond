// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package main

import (
	"bytes"
	"context"
	"crypto/ed25519"
	"crypto/sha256"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"os"
	"path/filepath"
	"sort"
	"strings"
	"syscall"
)

const receipt = ".diamond-ota"

var errKeep = errors.New("cannot verify the existing update/ folder on the SD or USB drive, keep it intact and use another drive")

func pending(name string, offered, installed uint64) error {
	return fmt.Errorf("update/ contains a pending %s version %d (installed %d), restart with the drive attached before retrying", name, offered, installed)
}

type inventory map[string]os.FileInfo

// Whole images are flat. Components have exactly one directory level below
// update/. Open that directory relative to its pinned parent on each use.
func openComponent(dir *os.File, slug string, expected os.FileInfo) (*os.File, error) {
	if !validSlug(slug) || expected == nil || !expected.IsDir() {
		return nil, errKeep
	}
	child, err := openDir(filepath.Join(anchor(dir), slug))
	if err != nil {
		return nil, err
	}
	if info, err := child.Stat(); err != nil || !unchanged(expected, info) {
		child.Close()
		return nil, errKeep
	}
	return child, nil
}

func contents(dir *os.File) (inventory, error) {
	out := make(inventory)
	if err := out.scan(dir, ""); err != nil {
		return nil, err
	}
	return out, nil
}

func (out inventory) scan(dir *os.File, prefix string) error {
	info, err := dir.Stat()
	if err != nil {
		return err
	}
	entries, err := dir.ReadDir(517)
	if err != nil && err != io.EOF || len(entries) >= 517 {
		return errKeep
	}
	dirs := 0
	for _, e := range entries {
		fi, err := e.Info()
		if err != nil || fi.Sys().(*syscall.Stat_t).Dev != info.Sys().(*syscall.Stat_t).Dev {
			return errKeep
		}
		if fi.IsDir() && prefix == "" && dirs < maxComponents {
			child, err := openComponent(dir, e.Name(), fi)
			if err != nil {
				return errKeep
			}
			err = out.scan(child, e.Name()+"/")
			child.Close()
			if err != nil {
				return err
			}
			dirs++
		} else if !fi.Mode().IsRegular() || fi.Sys().(*syscall.Stat_t).Nlink != 1 {
			return errKeep
		}
		out[prefix+e.Name()] = fi
	}
	return nil
}

// The receipt identifies the board and the exact set of files, including
// which delta blocks were actually downloaded. It confers no trust by itself.
func (c *client) receiptPrefix(files inventory) []byte {
	names := make([]string, 0, len(files))
	for name := range files {
		if name != receipt {
			names = append(names, name)
		}
	}
	sort.Strings(names)
	list, _ := json.Marshal(names)
	return []byte(fmt.Sprintf("Diamond OTA 1\n%s\n%s\n%x\n", c.board, c.arch, sha256.Sum256(list)))
}

func (c *client) mark(dir *os.File, o offer) error {
	files, err := contents(dir)
	if err != nil {
		return err
	}
	return save(filepath.Join(anchor(dir), receipt), func(f *os.File) error {
		if _, err := f.Write(c.receiptPrefix(files)); err != nil {
			return err
		}
		return json.NewEncoder(f).Encode(o)
	})
}

type previous struct {
	dir   *os.File
	files inventory
}

func unchanged(a, b os.FileInfo) bool {
	return a != nil && b != nil && os.SameFile(a, b) && a.Mode() == b.Mode() &&
		a.Size() == b.Size() && a.ModTime().Equal(b.ModTime())
}

func (p *previous) read(name string, check func(io.Reader) error) error {
	if p.files[name] == nil || !p.files[name].Mode().IsRegular() {
		return errKeep
	}
	dir, file := p.dir, name
	if slug, leaf, ok := strings.Cut(name, "/"); ok {
		child, err := openComponent(dir, slug, p.files[slug])
		if err != nil {
			return err
		}
		defer child.Close()
		dir, file = child, leaf
	}
	f, err := os.OpenFile(filepath.Join(anchor(dir), file), os.O_RDONLY|syscall.O_NOFOLLOW|syscall.O_NONBLOCK, 0)
	if err != nil {
		return err
	}
	defer f.Close()
	if info, err := f.Stat(); err != nil || !unchanged(p.files[name], info) {
		return errKeep
	}
	return check(f)
}

func checkImage(r io.Reader, n int64, digest string) error {
	h := sha256.New()
	if _, err := io.CopyN(h, r, n); err != nil || fmt.Sprintf("%x", h.Sum(nil)) != digest {
		return errKeep
	}
	return requireEOF(r)
}

func (c *client) verifyStoredParts(ctx context.Context, p *previous, slug string, m *manifest, buf []byte) error {
	for _, part := range m.parts {
		if err := ctx.Err(); err != nil {
			return err
		}
		name := fmt.Sprintf("%s/%x.ctw", slug, part.hash)
		if err := p.read(name, func(r io.Reader) error {
			var tag [17]byte
			return c.readPart(r, m, part.hash, tag[:], buf[:part.size])
		}); err != nil {
			return err
		}
	}
	return nil
}

// Use the oldest incoming version so a mixed catalog cannot use one newer
// component to displace a newer pending release. The final decision is based
// on the selected signed payloads, never the host's preflight hint.
func (o offer) oldestVersion() uint64 {
	var oldest uint64
	include := func(img *image) {
		v, _ := decimal(img.Version)
		if oldest == 0 || v < oldest {
			oldest = v
		}
	}
	if o.Boot != nil {
		include(o.Boot)
	}
	if o.Apps != nil {
		include(o.Apps)
	}
	for _, item := range o.Components {
		include(&item.image)
	}
	return oldest
}

// Preflight checks the inventory, signed indexes, versions and lengths before
// upload. Only the full check under the drive lock authorizes a rename.
func (c *client) checkPrevious(ctx context.Context, p *previous, local installed, full bool, incoming uint64) error {
	var o offer
	err := p.read(receipt, func(r io.Reader) error {
		data, err := io.ReadAll(io.LimitReader(r, maxJSON+1))
		prefix := c.receiptPrefix(p.files)
		if err != nil || len(data) > maxJSON || !bytes.HasPrefix(data, prefix) {
			return errKeep
		}
		o, err = decodeOffer(data[len(prefix):])
		return err
	})
	if err != nil || o.Apps == nil && o.Boot == nil && len(o.Components) == 0 ||
		o.Apps != nil && len(o.Components) != 0 {
		return errKeep
	}
	expected := 1 // receipt
	if len(o.Components) > 0 {
		var buf []byte
		if full {
			buf = make([]byte, blockSize)
		}
		for _, item := range o.Components {
			floor, err := c.componentFloor(item.Slug, local.apps)
			if err != nil {
				return errKeep
			}
			var m *manifest
			err = p.read(item.Slug+"/"+componentIndex, func(r io.Reader) error {
				var err error
				m, err = c.verifyComponent(item, r)
				return err
			})
			if err != nil {
				return errKeep
			}
			if m.version > floor && m.version >= incoming {
				return pending(item.Slug, m.version, floor)
			}
			expected += 2 + len(m.parts) // directory, manifest and unique payloads
			if !full {
				for _, part := range m.parts {
					fi := p.files[fmt.Sprintf("%s/%x.ctw", item.Slug, part.hash)]
					if fi == nil || !fi.Mode().IsRegular() || fi.Size() != int64(17+part.size) {
						return errKeep
					}
				}
				continue
			}
			if err := c.verifyStoredParts(ctx, p, item.Slug, m, buf); err != nil {
				if ctx.Err() != nil {
					return ctx.Err()
				}
				return errKeep
			}
		}
	}
	for kind, img := range map[byte]*image{boot: o.Boot, apps: o.Apps} {
		if img == nil {
			continue
		}
		name, installedVersion := "apps.ctw", local.apps
		if kind == boot {
			name, installedVersion = "update.ctw", local.boot
		} else if c.componentDir != "" {
			installedVersion, err = c.componentFloor("", local.apps)
			if err != nil {
				return errKeep
			}
		}
		blocks := (img.Bytes + blockSize - 1) / blockSize
		var m *manifest
		err = p.read(name, func(r io.Reader) error {
			raw := make([]byte, headerSize+blocks*sha256.Size+ed25519.SignatureSize)
			if _, err := io.ReadFull(r, raw); err != nil {
				return err
			}
			m, err = c.verifyManifest(kind, img, raw)
			if err != nil {
				return errKeep
			}
			if m.version > installedVersion && m.version >= incoming {
				return pending(name, m.version, installedVersion)
			}
			if kind == boot {
				if !full {
					if p.files[name].Size() != int64(len(raw))+img.Bytes {
						return errKeep
					}
					return nil
				}
				return checkImage(r, img.Bytes, img.SHA256)
			}
			return requireEOF(r)
		})
		if err != nil {
			return err
		}
		expected++
		if kind == boot {
			if c.board == "joinet-j13" {
				if st := p.files["stock-boot.img"]; st == nil || !st.Mode().IsRegular() || st.Size() != stockSize ||
					full && p.read("stock-boot.img", func(r io.Reader) error { return checkImage(r, stockSize, stockHash) }) != nil {
					return errKeep
				}
				expected++
			}
			continue
		}
		var buf []byte
		if full {
			buf = make([]byte, blockSize)
		}
		seen := map[string]bool{}
		for i := int64(0); i < blocks; i++ {
			if err := ctx.Err(); err != nil {
				return err
			}
			hash := [32]byte(m.signed[headerSize+i*sha256.Size:][:sha256.Size])
			part := fmt.Sprintf("%x.ctw", hash)
			// Only the first block is mandatory for a delta download.
			if seen[part] || i != 0 && p.files[part] == nil {
				continue
			}
			n := min(blockSize, img.Bytes-i*blockSize)
			if fi := p.files[part]; fi == nil || !fi.Mode().IsRegular() || fi.Size() != 17+n {
				return errKeep
			}
			if full {
				err = p.read(part, func(r io.Reader) error {
					var tag [17]byte
					return c.readPart(r, m, hash, tag[:], buf[:n])
				})
				if err != nil {
					return errKeep
				}
			}
			seen[part] = true
			expected++
		}
	}
	if len(p.files) != expected {
		return errKeep
	}
	return nil
}

func (c *client) inspectPrevious(ctx context.Context, path string, local installed, full bool, incoming uint64) (*previous, error) {
	dir, err := openDir(path)
	if os.IsNotExist(err) {
		return nil, nil
	}
	if err != nil {
		return nil, errKeep
	}
	files, err := contents(dir)
	if err != nil || len(files) == 0 {
		dir.Close()
		return nil, err
	}
	p := &previous{dir, files}
	if err := c.checkPrevious(ctx, p, local, full, incoming); err != nil {
		dir.Close()
		return nil, err
	}
	return p, nil
}

func (p *previous) matches(path string) bool {
	dir, err := openDir(path)
	if err != nil {
		return false
	}
	defer dir.Close()
	return p.matchesDir(dir)
}

func (p *previous) matchesDir(dir *os.File) bool {
	a, err := dir.Stat()
	b, e := p.dir.Stat()
	if err != nil || e != nil || !os.SameFile(a, b) {
		return false
	}
	files, err := contents(dir)
	if err != nil || len(files) != len(p.files) {
		return false
	}
	for name, info := range p.files {
		if !unchanged(files[name], info) {
			return false
		}
	}
	return true
}

func (p *previous) archive(root *os.File, dest string) (string, error) {
	if !sameDir(root) || !p.matches(dest) {
		return "", errKeep
	}
	backup, err := os.MkdirTemp(anchor(root), ".diamond-installed-")
	if err != nil {
		return "", err
	}
	if err := syscall.Rename(dest, backup); err != nil {
		_ = syscall.Rmdir(backup)
		return "", err
	}
	if !p.matches(backup) {
		return "", errors.Join(errKeep, syscall.Rename(backup, dest))
	}
	return backup, nil
}

// Only a previous boot's fully installed, receipt-owned transfer qualifies.
// A partial install or a deferred restart still needs the original directory.
func (c *client) cleanupInstalled(ctx context.Context, root *os.File, local installed) error {
	if err := syscall.Flock(int(root.Fd()), syscall.LOCK_EX|syscall.LOCK_NB); err != nil {
		return err
	}
	defer syscall.Flock(int(root.Fd()), syscall.LOCK_UN)
	dest := filepath.Join(anchor(root), "update")
	// This check repeats while the card is mounted. Check every version
	// before reading large payloads when even one component is pending.
	old, err := c.inspectPrevious(ctx, dest, local, false, 0)
	if err != nil || old == nil {
		return err
	}
	defer old.dir.Close()
	if err := c.checkPrevious(ctx, old, local, true, 0); err != nil {
		return err
	}
	if err := ctx.Err(); err != nil {
		return err
	}
	backup, err := old.archive(root, dest)
	if err != nil {
		return err
	}
	return retireVerified(root, backup, old)
}

// A paired operator can move a consumed download aside without installing
// anything. Never take a path from the host or touch pending downloads.
func (c *client) checkMedia(ctx context.Context, root *os.File, local installed, incoming uint64, recover bool, authorized func() bool) (string, error) {
	lock := syscall.LOCK_SH
	if recover {
		lock = syscall.LOCK_EX
	}
	if err := syscall.Flock(int(root.Fd()), lock|syscall.LOCK_NB); err != nil {
		return "", fmt.Errorf("lock update drive: %w", err)
	}
	defer syscall.Flock(int(root.Fd()), syscall.LOCK_UN)
	dest := filepath.Join(anchor(root), "update")
	if recover {
		incoming = 0 // No new release was supplied. Only installed files qualify.
	}
	old, err := c.inspectPrevious(ctx, dest, local, recover, incoming)
	if err != nil {
		return "", err
	}
	if old == nil {
		return "Update drive ready. No files in update/.", nil
	}
	defer old.dir.Close()
	if !recover {
		return "Existing managed update can be replaced. Payloads will be verified at commit.", nil
	}
	if err := ctx.Err(); err != nil {
		return "", err
	}
	if !authorized() {
		return "", errors.New("update authorization expired")
	}
	backup, err := old.archive(root, dest)
	if err != nil {
		return "", err
	}
	if err := root.Sync(); err != nil {
		return "", err
	}
	return "Verified installed update preserved in " + filepath.Base(backup) + "/", nil
}

// Older tablet kernels lack renameat2. Move a verified, installed or superseded
// download aside, then publish the new directory with a single rename.
// If publication fails, restore the old one without overwriting user files.
func publish(root *os.File, temp, dest string, old *previous) error {
	if old == nil {
		return syscall.Rename(temp, dest)
	}
	backup, err := old.archive(root, dest)
	if err != nil {
		return err
	}
	if err := syscall.Rename(temp, dest); err != nil {
		return errors.Join(err, syscall.Rename(backup, dest))
	}
	return retireVerified(root, backup, old)
}

func retireVerified(root *os.File, backup string, old *previous) error {
	if err := root.Sync(); err != nil {
		return err
	}
	retired, err := openDir(backup)
	if err != nil {
		return err
	}
	defer retired.Close()
	if !old.matchesDir(retired) {
		return errKeep
	}
	if err := old.files.retire(retired, ""); err != nil {
		return err
	}
	return root.Sync()
}

// Remove only checked names via the open directory. Never follow a
// substituted path or recursively delete contents supplied by the drive.
func (files inventory) retire(dir *os.File, prefix string) error {
	for name, info := range files {
		leaf, ok := strings.CutPrefix(name, prefix)
		if !ok || strings.Contains(leaf, "/") {
			continue
		}
		if info.IsDir() {
			child, err := openComponent(dir, leaf, info)
			if err != nil {
				return err
			}
			err = files.retire(child, name+"/")
			child.Close()
			if err != nil {
				return err
			}
			continue
		}
		path := filepath.Join(anchor(dir), leaf)
		current, err := os.Lstat(path)
		if err != nil || !unchanged(current, info) {
			return errKeep
		}
		if err := syscall.Unlink(path); err != nil {
			return err
		}
	}
	if !sameDir(dir) {
		return errKeep
	}
	return syscall.Rmdir(dir.Name())
}
