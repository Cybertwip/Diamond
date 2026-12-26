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
	"net/http"
	"os"
	"path/filepath"
	"syscall"
)

const (
	apps       = 1
	boot       = 2
	blockSize  = 4 << 20
	headerSize = 64
	stockSize  = 11585536
	stockHash  = "0b46d3a46f1acc1f03d0e8e1b967921bbdd29e91415a31bc110ef5f10485fba0"
)

type manifest struct {
	*image
	signed  []byte
	version uint64
	body    io.ReadCloser   // boot payload only, when staging
	parts   []componentPart // unique component blocks in first-occurrence order
}

func requireEOF(r io.Reader) error {
	var extra [1]byte
	if _, err := io.ReadFull(r, extra[:]); err != io.EOF {
		return errors.New("unexpected end of update file or trailing bytes")
	}
	return nil
}

// The advertised length only bounds a read of at most 16 KiB of hashes.
// Verify the signature before using any offset or part name from the header.
func (c *client) readManifest(ctx context.Context, kind byte, img *image, check bool) (*manifest, error) {
	n := int((img.Bytes + blockSize - 1) / blockSize)
	length := int64(headerSize + n*sha256.Size + ed25519.SignatureSize)
	name := "apps.ctw"
	total, prefix := length, int64(0)
	if kind == boot {
		name = "update.ctw"
		total += img.Bytes
		if check {
			prefix = length
		}
	}
	res, err := c.get(ctx, img.path(name), prefix)
	if err != nil {
		return nil, err
	}
	keep := false
	defer func() {
		if !keep {
			res.Body.Close()
		}
	}()
	if res.StatusCode == http.StatusPartialContent {
		if res.Header.Get("Content-Range") != fmt.Sprintf("bytes 0-%d/%d", length-1, total) {
			return nil, errors.New("wrong signed update header range")
		}
		total = length
	}
	if res.ContentLength >= 0 && res.ContentLength != total {
		return nil, errors.New("incorrect CTW file length")
	}
	raw := make([]byte, length)
	if _, err := io.ReadFull(res.Body, raw); err != nil {
		return nil, err
	}
	if total == length {
		if err := requireEOF(res.Body); err != nil {
			return nil, err
		}
	}
	m, err := c.verifyManifest(kind, img, raw)
	if err != nil {
		return nil, err
	}
	if kind == boot && !check {
		keep = true
		m.body = res.Body
	}
	return m, nil
}

// Reuse the same verification when identifying an earlier download on disk.
func (c *client) verifyManifest(kind byte, img *image, raw []byte) (*manifest, error) {
	board := uint16(0)
	if kind == boot {
		board = c.id
	}
	sig := len(raw) - ed25519.SignatureSize
	if !ed25519.Verify(c.key, raw[:sig], raw[sig:]) {
		return nil, errors.New("invalid CTW signature")
	}
	le := binary.LittleEndian
	v := le.Uint64(raw[12:])
	offered, _ := decimal(img.Version)
	if string(raw[:8]) != "DMCTW003" || raw[8] != kind || raw[9] != c.bits || le.Uint16(raw[10:]) != board ||
		v == 0 || v != offered || le.Uint64(raw[20:]) != uint64(img.Bytes) || le.Uint32(raw[28:]) != blockSize ||
		hex.EncodeToString(raw[32:64]) != img.SHA256 {
		return nil, errors.New("signed CTW header does not match the device and offer")
	}
	return &manifest{image: img, signed: raw, version: v}, nil
}

func (c *client) part(ctx context.Context, dir string, m *manifest, hash [32]byte, data []byte, seen map[[32]byte]bool) error {
	name := hex.EncodeToString(hash[:]) + ".ctw"
	path := filepath.Join(dir, name)
	var r io.ReadCloser
	if seen[hash] {
		f, err := os.OpenFile(path, os.O_RDONLY|syscall.O_NOFOLLOW|syscall.O_NONBLOCK, 0)
		if err != nil {
			return err
		}
		r = f
	} else {
		res, err := c.get(ctx, m.path(name), 0)
		if err != nil {
			return err
		}
		r = res.Body
	}
	defer r.Close()
	var tag [17]byte
	if err := c.readPart(r, m, hash, tag[:], data); err != nil {
		return err
	}
	if seen[hash] {
		return nil
	}
	if seen != nil {
		seen[hash] = true
	}
	return save(path, func(f *os.File) error {
		if _, err := f.Write(tag[:]); err != nil {
			return err
		}
		_, err := f.Write(data)
		return err
	})
}

func (c *client) readPart(r io.Reader, m *manifest, hash [32]byte, tag, data []byte) error {
	if _, err := io.ReadFull(r, tag); err != nil {
		return err
	}
	version := binary.LittleEndian.Uint64(tag[9:])
	if string(tag[:8]) != "DMBLK003" || tag[8] != c.bits || version == 0 || version > m.version ||
		m.parts != nil && version != m.version {
		return errors.New("incompatible app block header")
	}
	if _, err := io.ReadFull(r, data); err != nil {
		return err
	}
	if err := requireEOF(r); err != nil {
		return err
	}
	if sha256.Sum256(data) != hash {
		return errors.New("incorrect app block digest")
	}
	return nil
}

// Hash the full prospective image in order, including implicit zero blocks
// and exact matches at the same offset on the currently installed device.
func (c *client) payload(ctx context.Context, dir string, m *manifest, dst io.Writer, current *os.File) error {
	buf := make([]byte, blockSize)
	zeroHash := sha256.Sum256(buf)
	seen := make(map[[32]byte]bool)
	digest := sha256.New()
	blocks := int((m.Bytes + blockSize - 1) / blockSize)
	label := "Apps"
	if dst != nil {
		label = "Boot"
	}
	for i := 0; i < blocks; i++ {
		if err := ctx.Err(); err != nil {
			return err
		}
		offset := int64(i) * blockSize
		data := buf[:min(int64(blockSize), m.Bytes-offset)]
		hash := [32]byte(m.signed[headerSize+i*32:][:32])
		if len(data) != len(buf) {
			clear(data)
			zeroHash = sha256.Sum256(data)
		}
		switch {
		case dst != nil:
			if _, err := io.ReadFull(m.body, data); err != nil {
				return err
			}
			if sha256.Sum256(data) != hash || i == 0 && string(data[:8]) != "ANDROID!" {
				return errors.New("invalid boot image block")
			}
			if _, err := dst.Write(data); err != nil {
				return err
			}
		case hash == zeroHash:
			clear(data)
		default:
			matched := false
			if current != nil && i != 0 {
				n, err := current.ReadAt(data, offset)
				matched = err == nil && n == len(data) && sha256.Sum256(data) == hash
			}
			if !matched {
				if err := c.part(ctx, dir, m, hash, data, seen); err != nil {
					return err
				}
			}
		}
		if dst == nil && i == 0 && (string(data[:8]) != "DMAPP003" || data[8] != c.bits ||
			binary.LittleEndian.Uint64(data[9:]) != m.version || string(data[512:520]) == "DMPEND03") {
			return errors.New("invalid installed apps version tag")
		}
		digest.Write(data)
		fmt.Fprintf(c.progress, "%s %d/%d\n", label, i+1, blocks)
	}
	if !bytes.Equal(digest.Sum(nil), m.signed[32:64]) {
		return errors.New("incorrect complete image digest")
	}
	if dst != nil {
		return requireEOF(m.body)
	}
	return nil
}

func (c *client) download(ctx context.Context, dir string, o offer, current *os.File) error {
	if len(o.Components) > 0 && (o.Apps != nil || c.componentDir == "") {
		return errors.New("cannot stage these components on this installation")
	}
	if o.Boot != nil {
		m, err := c.readManifest(ctx, boot, o.Boot, false)
		if err != nil {
			return err
		}
		err = save(filepath.Join(dir, "update.ctw"), func(f *os.File) error {
			if _, err := f.Write(m.signed); err != nil {
				return err
			}
			return c.payload(ctx, dir, m, f, nil)
		})
		m.body.Close()
		if err != nil {
			return err
		}
		if c.board == "joinet-j13" {
			fmt.Fprintln(c.progress, "Checking stock boot")
			res, err := c.get(ctx, m.path("stock-boot.img"), 0)
			if err != nil {
				return err
			}
			err = save(filepath.Join(dir, "stock-boot.img"), func(f *os.File) error {
				h := sha256.New()
				n, err := io.Copy(io.MultiWriter(f, h), io.LimitReader(res.Body, stockSize+1))
				if err != nil {
					return err
				}
				if n != stockSize || hex.EncodeToString(h.Sum(nil)) != stockHash {
					return errors.New("incorrect J13 stock boot image")
				}
				return nil
			})
			res.Body.Close()
			if err != nil {
				return err
			}
		}
	}
	if o.Apps != nil {
		m, err := c.readManifest(ctx, apps, o.Apps, false)
		if err != nil {
			return err
		}
		if err := c.payload(ctx, dir, m, nil, current); err != nil {
			return err
		}
		return save(filepath.Join(dir, "apps.ctw"), func(f *os.File) error {
			_, err := f.Write(m.signed)
			return err
		})
	}
	if len(o.Components) > 0 {
		buf := make([]byte, blockSize)
		for _, item := range o.Components {
			if err := c.downloadComponent(ctx, dir, item, buf); err != nil {
				return err
			}
		}
	}
	return nil
}
