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
	"syscall"
)

const receipt = ".diamond-ota"

var errKeep = errors.New("the drive contains an unrecognized or pending update, keep or move it before downloading")

type inventory map[string]os.FileInfo

// A completed download is flat, with at most 512 app parts, two signed
// headers, a stock image and our receipt. Do not follow links or cross mounts.
func contents(dir *os.File) (inventory, error) {
	info, err := dir.Stat()
	if err != nil {
		return nil, err
	}
	entries, err := dir.ReadDir(517)
	if err != nil && err != io.EOF || len(entries) >= 517 {
		return nil, errKeep
	}
	out := make(inventory)
	for _, e := range entries {
		fi, err := e.Info()
		if err != nil || !fi.Mode().IsRegular() || fi.Sys().(*syscall.Stat_t).Nlink != 1 ||
			fi.Sys().(*syscall.Stat_t).Dev != info.Sys().(*syscall.Stat_t).Dev {
			return nil, errKeep
		}
		out[e.Name()] = fi
	}
	return out, nil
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
	if p.files[name] == nil {
		return errKeep
	}
	f, err := os.OpenFile(filepath.Join(anchor(p.dir), name), os.O_RDONLY|syscall.O_NOFOLLOW|syscall.O_NONBLOCK, 0)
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

// Only retire our own already-installed update. Check the signed versions,
// every file's contents and the exact whitelist, even on writable media.
func (c *client) verifyPrevious(ctx context.Context, p *previous, local installed) error {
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
	if err != nil || o.Apps == nil && o.Boot == nil {
		return errKeep
	}
	expected := 1 // receipt
	for kind, img := range map[byte]*image{boot: o.Boot, apps: o.Apps} {
		if img == nil {
			continue
		}
		name, installedVersion := "apps.ctw", local.apps
		if kind == boot {
			name, installedVersion = "update.ctw", local.boot
		}
		blocks := (img.Bytes + blockSize - 1) / blockSize
		var m *manifest
		err = p.read(name, func(r io.Reader) error {
			raw := make([]byte, headerSize+blocks*sha256.Size+ed25519.SignatureSize)
			if _, err := io.ReadFull(r, raw); err != nil {
				return err
			}
			m, err = c.verifyManifest(kind, img, raw)
			if err != nil || m.version > installedVersion {
				return errKeep
			}
			if kind == boot {
				return checkImage(r, img.Bytes, img.SHA256)
			}
			return requireEOF(r)
		})
		if err != nil {
			return errKeep
		}
		expected++
		if kind == boot {
			if c.board == "joinet-j13" {
				if p.read("stock-boot.img", func(r io.Reader) error { return checkImage(r, stockSize, stockHash) }) != nil {
					return errKeep
				}
				expected++
			}
			continue
		}
		buf := make([]byte, blockSize)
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
			err = p.read(part, func(r io.Reader) error {
				var tag [17]byte
				return c.readPart(r, m, hash, tag[:], buf[:min(blockSize, img.Bytes-i*blockSize)])
			})
			if err != nil {
				return errKeep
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

func (c *client) prior(ctx context.Context, path string, local installed) (*previous, error) {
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
	if err := c.verifyPrevious(ctx, p, local); err != nil {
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

// Older tablet kernels lack renameat2. Move only a verified, already consumed
// directory aside, then publish the new directory with a single rename.
// If publication fails, restore the old one without overwriting user files.
func publish(root *os.File, temp, dest string, old *previous) error {
	if old == nil {
		return syscall.Rename(temp, dest)
	}
	if !old.matches(dest) {
		return errKeep
	}
	backup, err := os.MkdirTemp(anchor(root), ".diamond-installed-")
	if err != nil {
		return err
	}
	if err := syscall.Rename(dest, backup); err != nil {
		_ = syscall.Rmdir(backup)
		return err
	}
	if !old.matches(backup) {
		err = errKeep
	} else {
		err = syscall.Rename(temp, dest)
	}
	if err != nil {
		return errors.Join(err, syscall.Rename(backup, dest))
	}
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
	// Delete only checked names via the open directory. Never follow a
	// substituted path or recursively delete contents supplied by the drive.
	for name, info := range old.files {
		path := filepath.Join(anchor(retired), name)
		current, err := os.Lstat(path)
		if err != nil || !unchanged(current, info) {
			return errKeep
		}
		if err := syscall.Unlink(path); err != nil {
			return err
		}
	}
	if !sameDir(retired) {
		return errKeep
	}
	return syscall.Rmdir(backup)
}
