// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package main

import (
	"bytes"
	"context"
	"crypto/ed25519"
	"crypto/sha256"
	"encoding/binary"
	"errors"
	"fmt"
	"io"
	"os"
	"path/filepath"
	"slices"
	"sort"
	"strconv"
	"strings"
)

// The transport writes to a private temporary directory on the chosen drive.
// The sender supplies signed indexes for the entire requested app closure,
// but only supplies payload blocks for files which actually need an update.
type localSource struct {
	previous
	manifests map[string]*manifest
}

// Derive the offer from the signed index on the device.
// verifyComponent checks the embedded slug, architecture and all bounds.
func (c *client) localIndex(slug string, r io.Reader) (*manifest, error) {
	const maxIndex = componentHeader + ((2<<30)/blockSize)*sha256.Size + ed25519.SignatureSize
	raw, err := io.ReadAll(io.LimitReader(r, maxIndex+1))
	if err != nil || len(raw) < componentHeader || len(raw) > maxIndex {
		return nil, errors.New("invalid local component index length")
	}
	img := image{
		Version: strconv.FormatUint(binary.LittleEndian.Uint64(raw[16:]), 10),
		Bytes:   int64(binary.LittleEndian.Uint64(raw[24:])),
		SHA256:  fmt.Sprintf("%x", sha256.Sum256(raw)),
	}
	return c.verifyComponent(component{slug, img}, bytes.NewReader(raw))
}

func (c *client) localOffer(ctx context.Context, high uint64) (offer, error) {
	var o offer
	source := c.local
	var slugs []string
	for name, file := range source.files {
		if file.IsDir() {
			slugs = append(slugs, name)
		}
	}
	sort.Strings(slugs)
	needed := make(map[string]bool)
	for _, slug := range slugs {
		if err := ctx.Err(); err != nil {
			return o, err
		}
		if deps, ok := dependencies[slug]; ok {
			for _, dep := range deps {
				needed[dep] = true
			}
		} else if !slices.Contains(runtimes, slug) {
			return o, fmt.Errorf("unsupported app update %q", slug)
		}
		err := source.read(slug+"/"+componentIndex, func(r io.Reader) error {
			m, err := c.localIndex(slug, r)
			if err != nil {
				return err
			}
			source.manifests[slug] = m
			o.Components = append(o.Components, component{slug, *m.image})
			return nil
		})
		if err != nil {
			return o, fmt.Errorf("%s index: %w", slug, err)
		}
	}
	if len(needed) == 0 {
		return o, errors.New("import requires an app")
	}
	for _, dep := range runtimes {
		if needed[dep] != (source.manifests[dep] != nil) {
			return o, fmt.Errorf("missing or unrelated %s index", dep)
		}
	}
	if err := c.selectComponents(ctx, &o, high); err != nil {
		return o, err
	}
	// No boot or full image, extraneous block, or skipped payload may enter
	// staging. The exact block hashes are checked during the move below.
	expected := 2 * len(slugs)
	for _, item := range o.Components {
		for _, part := range source.manifests[item.Slug].parts {
			name := fmt.Sprintf("%s/%x.ctw", item.Slug, part.hash)
			if f := source.files[name]; f == nil || f.Size() != int64(17+part.size) {
				return o, fmt.Errorf("missing or incomplete %s block", item.Slug)
			}
			expected++
		}
	}
	if len(source.files) != expected {
		return o, errors.New("unexpected files in app update")
	}
	return o, nil
}

// Pin imports to a private temporary directory on the selected update drive.
func openImport(media *os.File, source string) (*previous, error) {
	parent, leaf := filepath.Dir(source), filepath.Base(source)
	if !filepath.IsAbs(source) || filepath.Clean(source) != source ||
		(parent != media.Name() && parent != anchor(media)) || strings.EqualFold(leaf, "update") {
		return nil, errors.New("invalid temporary update directory")
	}
	dir, err := openDir(filepath.Join(anchor(media), leaf))
	if err != nil {
		return nil, err
	}
	files, err := contents(dir)
	if err != nil {
		dir.Close()
		return nil, errors.New("invalid files in temporary update directory")
	}
	return &previous{dir, files}, nil
}

// Move only the exact entry verified under the pinned source.
func (p *previous) moveImport(name, root string) error {
	from, to := filepath.Join(anchor(p.dir), name), filepath.Join(root, name)
	if st, err := os.Lstat(from); err != nil || !sameDir(p.dir) || !unchanged(p.files[name], st) {
		return errors.New("source changed during import")
	}
	if err := os.Rename(from, to); err != nil {
		return err
	}
	if st, err := os.Lstat(to); err != nil || !os.SameFile(p.files[name], st) {
		return errors.New("file changed during import")
	}
	return nil
}

// Pin the source under the mounted drive and keep import state private to
// this call. No HTTP transport is involved in local verification or staging.
func (c client) importComponents(ctx context.Context, media *os.File, source string, current installed) error {
	if c.componentDir == "" || current.apps == 0 {
		return errors.New("component updates unavailable on this installation")
	}
	p, err := openImport(media, source)
	if err != nil {
		return err
	}
	defer p.dir.Close()
	c.local = &localSource{*p, make(map[string]*manifest)}
	c.http = nil
	o, err := c.localOffer(ctx, current.apps)
	if err != nil {
		return err
	}
	if len(o.Components) == 0 {
		fmt.Fprintln(c.progress, "Apps already up to date")
		return nil
	}
	return c.stage(ctx, media, o, nil, current)
}

// Reuse verified payloads in place, including on FAT where hard links are
// unavailable. The destination remains private until the entire set passes.
func (c *client) moveComponent(ctx context.Context, root string, item component, m *manifest, buf []byte) error {
	p := &c.local.previous
	dir, err := openComponent(p.dir, item.Slug, p.files[item.Slug])
	if err != nil {
		return err
	}
	defer dir.Close()
	if err := p.read(item.Slug+"/"+componentIndex, func(r io.Reader) error {
		return checkImage(r, int64(len(m.signed)), item.SHA256)
	}); err != nil {
		return fmt.Errorf("%s index changed during import: %w", item.Slug, err)
	}
	if err := c.verifyStoredParts(ctx, p, item.Slug, m, buf); err != nil {
		return fmt.Errorf("%s payload: %w", item.Slug, err)
	}
	if err := p.moveImport(item.Slug, root); err != nil {
		return err
	}
	return dir.Sync()
}
