// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package main

import (
	"context"
	"crypto/ed25519"
	"crypto/sha256"
	"encoding/binary"
	"encoding/hex"
	"errors"
	"io"
	"os"
	"strconv"
)

// Usable boot slots in ctw-boot.h. Pixi reserves 2 MiB for the console.
// J13 retains the stock kernel and permits a ramdisk of up to 16 MiB.
func (c *client) bootLimit() int64 {
	return map[uint16]int64{1: 30 << 20, 2: 9 << 20, 3: 8962048 + 16<<20}[c.id]
}

// A local boot CTW includes its own signed offer. Bound the hash list from
// the fixed-size header before authenticating the board, role and payload.
func (c *client) bootIndex(r io.Reader, size int64) (*manifest, error) {
	var head [headerSize]byte
	if _, err := io.ReadFull(r, head[:]); err != nil {
		return nil, err
	}
	img := &image{
		Version: strconv.FormatUint(binary.LittleEndian.Uint64(head[12:]), 10),
		Bytes:   int64(binary.LittleEndian.Uint64(head[20:])),
		SHA256:  hex.EncodeToString(head[32:]),
	}
	if !validImage(img, 8, c.bootLimit()) {
		return nil, errors.New("invalid boot version or image size for this board")
	}
	blocks := (img.Bytes + blockSize - 1) / blockSize
	length := headerSize + blocks*sha256.Size + ed25519.SignatureSize
	if size != length+img.Bytes {
		return nil, errors.New("incorrect boot CTW length")
	}
	raw := make([]byte, length)
	copy(raw, head[:])
	if _, err := io.ReadFull(r, raw[headerSize:]); err != nil {
		return nil, err
	}
	return c.verifyManifest(boot, img, raw)
}

// Stage one board update through the normal OTA receipt and pending-update
// checks. On J13 the verifier also needs the exact factory recovery image.
func (c client) importBoot(ctx context.Context, media *os.File, source string, current installed) error {
	p, err := openImport(media, source)
	if err != nil {
		return err
	}
	defer p.dir.Close()
	const name, stock = "update.ctw", "stock-boot.img"
	expected := 1
	if c.board == "joinet-j13" {
		expected++
		if st := p.files[stock]; st == nil || !st.Mode().IsRegular() || st.Size() != stockSize {
			return errors.New("expected the J13 stock boot image")
		}
	}
	if len(p.files) != expected || p.files[name] == nil || !p.files[name].Mode().IsRegular() {
		return errors.New("expected only the board update files")
	}
	return p.read(name, func(r io.Reader) error {
		m, err := c.bootIndex(r, p.files[name].Size())
		if err != nil {
			return err
		}
		if m.version <= current.boot {
			return errors.New("incoming board update must be newer than the installed version")
		}
		m.body = io.NopCloser(r)
		return c.stageFiles(ctx, media, offer{Boot: m.image}, current, func(dir string) error {
			// Use the OTA payload verifier to authenticate each block, Android
			// magic and full digest before reusing the file on this drive.
			if err := c.payload(ctx, dir, m, io.Discard, nil); err != nil {
				return err
			}
			if c.board == "joinet-j13" {
				if err := p.read(stock, func(src io.Reader) error {
					if err := checkImage(src, stockSize, stockHash); err != nil {
						return errors.New("incorrect J13 stock boot image")
					}
					return p.moveImport(stock, dir)
				}); err != nil {
					return err
				}
			}
			return p.moveImport(name, dir)
		})
	})
}
