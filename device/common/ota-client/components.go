// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package main

import (
	"bytes"
	"context"
	"crypto/ed25519"
	"crypto/sha256"
	"encoding/binary"
	"encoding/hex"
	"errors"
	"fmt"
	"io"
	"os"
	"path/filepath"
	"regexp"
)

const (
	maxComponents   = 128
	componentHeader = 104 // <8sB7xQQII64s
	componentIndex  = "component.ctw"
)

var slugPattern = regexp.MustCompile(`^[a-z0-9]+(-[a-z0-9]+)*$`)

func validSlug(slug string) bool {
	return len(slug) <= 63 && slug != "full" && slug != "base" && slugPattern.MatchString(slug)
}

type component struct {
	Slug string `json:"slug"`
	image
}

// The global tag is the high-water mark across all components. Untouched
// components keep the original whole-image version until their first update.
func (c *client) componentFloor(slug string, high uint64) (uint64, error) {
	if c.componentDir == "" || high == 0 {
		return 0, errors.New("component updates unavailable on this installation")
	}
	dir, err := os.Lstat(c.componentDir)
	if os.IsNotExist(err) {
		return high, nil
	}
	if err != nil || !dir.IsDir() {
		return 0, errors.New("invalid installed component directory")
	}
	read := func(name string) (uint64, error) {
		path := filepath.Join(c.componentDir, name)
		info, err := os.Lstat(path)
		if err != nil {
			return 0, err
		}
		if !info.Mode().IsRegular() || info.Size() > 21 {
			return 0, errors.New("invalid installed component marker")
		}
		return readDecimal(path)
	}
	base, err := read("base")
	if err != nil || base == 0 || base > high {
		return 0, errors.New("invalid installed base version")
	}
	if slug == "" {
		return base, nil
	}
	v, err := read(slug)
	if os.IsNotExist(err) {
		return base, nil
	}
	if err != nil || v <= base || v > high {
		return 0, errors.New("invalid installed component version")
	}
	return v, nil
}

func (c *client) selectComponents(o *offer, high uint64) error {
	if c.componentDir == "" {
		o.Components = nil
		return nil
	}
	selected := o.Components[:0]
	for _, item := range o.Components {
		floor, err := c.componentFloor(item.Slug, high)
		if err != nil {
			return err
		}
		if version, _ := decimal(item.Version); version > floor {
			selected = append(selected, item)
		}
	}
	o.Components = selected
	if len(selected) > 0 {
		// Whole-image replacement and file-level updates are exclusive.
		o.Apps = nil
	}
	return nil
}

func (c *client) readComponent(ctx context.Context, item component) (*manifest, error) {
	res, err := c.get(ctx, item.path(componentIndex), 0)
	if err != nil {
		return nil, err
	}
	defer res.Body.Close()
	return c.verifyComponent(item, res.Body)
}

// Unlike full images, the advertised SHA-256 covers the entire signed
// manifest. Its ordered hashes authenticate every payload block, even zeroes.
func (c *client) verifyComponent(item component, r io.Reader) (*manifest, error) {
	if !validSlug(item.Slug) || !validImage(&item.image, 17, 2<<30) {
		return nil, errors.New("invalid component offer")
	}
	count := int((item.Bytes + blockSize - 1) / blockSize)
	body := componentHeader + count*sha256.Size
	raw := make([]byte, body+ed25519.SignatureSize)
	if _, err := io.ReadFull(r, raw); err != nil {
		return nil, err
	}
	if err := requireEOF(r); err != nil {
		return nil, err
	}
	digest := sha256.Sum256(raw)
	if hex.EncodeToString(digest[:]) != item.SHA256 || !ed25519.Verify(c.key, raw[:body], raw[body:]) {
		return nil, errors.New("invalid component digest or signature")
	}
	le := binary.LittleEndian
	version, _ := decimal(item.Version)
	files := le.Uint32(raw[36:])
	if string(raw[:8]) != "DMCMP001" || raw[8] != c.bits || !bytes.Equal(raw[9:16], make([]byte, 7)) ||
		le.Uint64(raw[16:]) != version || le.Uint64(raw[24:]) != uint64(item.Bytes) ||
		le.Uint32(raw[32:]) != blockSize || files == 0 || files > 65536 || int64(files)*17 > item.Bytes ||
		string(bytes.TrimRight(raw[40:componentHeader], "\x00")) != item.Slug {
		return nil, errors.New("signed component does not match the device and offer")
	}
	m := &manifest{image: &item.image, signed: raw, version: version}
	seen := make(map[[32]byte]int)
	for i := 0; i < count; i++ {
		hash := [32]byte(raw[componentHeader+i*sha256.Size:][:sha256.Size])
		n := int(min(blockSize, item.Bytes-int64(i)*blockSize))
		if previous, ok := seen[hash]; ok {
			if previous != n {
				return nil, errors.New("inconsistent component block sizes")
			}
			continue
		}
		seen[hash] = n
		m.parts = append(m.parts, componentPart{hash, n})
	}
	return m, nil
}

type componentPart struct {
	hash [32]byte
	size int
}

func (c *client) downloadComponent(ctx context.Context, root string, item component, buf []byte) error {
	m, err := c.readComponent(ctx, item)
	if err != nil {
		return err
	}
	path := filepath.Join(root, item.Slug)
	if err := os.Mkdir(path, 0700); err != nil {
		return err
	}
	dir, err := openDir(path)
	if err != nil {
		return err
	}
	defer dir.Close()
	for i, part := range m.parts {
		if err := c.part(ctx, anchor(dir), m, part.hash, buf[:part.size], nil); err != nil {
			return err
		}
		fmt.Fprintf(c.progress, "%s %d/%d\n", item.Slug, i+1, len(m.parts))
	}
	if err := save(filepath.Join(anchor(dir), componentIndex), func(f *os.File) error {
		_, err := f.Write(m.signed)
		return err
	}); err != nil {
		return err
	}
	if !sameDir(dir) {
		return errors.New("component directory changed during download")
	}
	return dir.Sync()
}
