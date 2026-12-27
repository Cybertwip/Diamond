// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package main

import (
	"bufio"
	"bytes"
	"compress/zlib"
	"context"
	"crypto/sha256"
	"encoding/binary"
	"encoding/hex"
	"errors"
	"fmt"
	"io"
	"io/fs"
	"os"
	"path/filepath"
	"strings"
	"syscall"
)

// FILE/STREAM are unchanged. ZFILE/ZSTREAM add a compressed length. REUSE
// carries only a compressed description of one signed component block.
// All file and session limits are charged against the expanded length.
type transferFile struct {
	name          string
	size, wire    uint64
	stream, reuse bool
}

func parseTransfer(fields []string) (transferFile, error) {
	var f transferFile
	invalid := errors.New("invalid app transfer")
	if len(fields) < 3 {
		return f, invalid
	}
	f.name = fields[1]
	n, err := decimal(fields[2])
	if err != nil || n == 0 || n > (30<<20)+384 {
		return f, invalid
	}
	f.size = n
	f.stream = fields[0] == "STREAM" || fields[0] == "ZSTREAM"
	switch fields[0] {
	case "FILE", "STREAM":
		if len(fields) != 3 {
			return f, invalid
		}
	case "ZFILE", "ZSTREAM", "REUSE":
		if len(fields) != 4 {
			return f, invalid
		}
		f.reuse = fields[0] == "REUSE"
		f.wire, err = decimal(fields[3])
		if err != nil || f.wire == 0 || f.wire >= n || f.reuse && f.wire > transferWindow {
			return f, invalid
		}
	default:
		return f, invalid
	}
	return f, nil
}

// Inflate while the next packets are arriving. Even a 30 MiB dashboard
// needs only a small input buffer. Reject both excess input and excess output.
func (l updateLink) inflate(ctx context.Context, dst io.Writer, f transferFile, limit int64) (int64, error) {
	r := frameReader{link: l, ctx: ctx, left: f.wire, stream: f.stream}
	encoded := bufio.NewReaderSize(&r, 32<<10)
	z, err := zlib.NewReader(encoded)
	if err != nil {
		return 0, err
	}
	defer z.Close()
	n, err := io.Copy(dst, io.LimitReader(z, limit))
	if err != nil {
		return 0, err
	}
	if requireEOF(z) != nil || encoded.Buffered() != 0 || r.left != 0 {
		return 0, errors.New("invalid compressed update length or checksum")
	}
	return n, nil
}

func (l updateLink) receiveFile(ctx context.Context, dst io.Writer, f transferFile) error {
	if f.reuse {
		return errors.New("unexpected reuse request")
	}
	if f.wire == 0 {
		return l.payload(ctx, dst, f.size, f.stream)
	}
	n, err := l.inflate(ctx, dst, f, int64(f.size))
	if err != nil {
		return err
	}
	if n != int64(f.size) {
		return errors.New("truncated compressed update")
	}
	return nil
}

// Copy only regular files under the read-only apps mount. The sender may
// suggest paths, never symlinks or paths to user data. No file contents or
// local digests travel back to the sender.
func installedRange(root *os.File, path string, off int64, dst []byte) bool {
	if root == nil || len(path) >= 4096 || !fs.ValidPath(path) || strings.ContainsAny(path, "\\\x00") ||
		!(strings.HasPrefix(path, "opt/diamond/runtime/") || strings.HasPrefix(path, "opt/diamond/share/licenses/") ||
			path == "opt/diamond/bin/diamond-app-supervisor") {
		return false
	}
	base, err := root.Stat()
	if err != nil {
		return false
	}
	dev := base.Sys().(*syscall.Stat_t).Dev
	parent := root
	for {
		part, rest, more := strings.Cut(path, "/")
		flags := os.O_RDONLY | syscall.O_NOFOLLOW | syscall.O_NONBLOCK
		if more {
			flags |= syscall.O_DIRECTORY
		}
		next, err := os.OpenFile(filepath.Join(anchor(parent), part), flags, 0)
		if parent != root {
			parent.Close()
		}
		if err != nil {
			return false
		}
		st, err := next.Stat()
		if err != nil || st.Sys().(*syscall.Stat_t).Dev != dev {
			next.Close()
			return false
		}
		if !more {
			defer next.Close()
			if !st.Mode().IsRegular() || off < 0 || off > st.Size()-int64(len(dst)) {
				return false
			}
			n, err := next.ReadAt(dst, off)
			return err == nil && n == len(dst)
		}
		parent, path = next, rest
	}
}

// The recipe contains a little-endian range count followed by ordered
// (position, length, file offset, path length, path) records. The remaining
// bytes fill the gaps, including CTW metadata and short files.
func rebuildBlock(ctx context.Context, root *os.File, recipe, block []byte) bool {
	if len(recipe) < 2 {
		return false
	}
	le := binary.LittleEndian
	count := int(le.Uint16(recipe))
	recipe = recipe[2:]
	if count == 0 || count > len(block)/1024 {
		return false
	}
	type span struct {
		start, end int
		offset     int64
		path       string
	}
	ranges := make([]span, 0, count)
	end, literals := 0, len(block)
	for i := 0; i < count; i++ {
		if len(recipe) < 14 {
			return false
		}
		start, size := int(le.Uint32(recipe)), int(le.Uint32(recipe[4:]))
		offset := int64(le.Uint32(recipe[8:]))
		n := int(le.Uint16(recipe[12:]))
		recipe = recipe[14:]
		if start < end || size < 1024 || start > len(block)-size || n == 0 || n > len(recipe) || n >= 4096 {
			return false
		}
		end = start + size
		literals -= size
		ranges = append(ranges, span{start, end, offset, string(recipe[:n])})
		recipe = recipe[n:]
	}
	if literals != len(recipe) {
		return false
	}
	end = 0
	for _, r := range ranges {
		if ctx.Err() != nil || !installedRange(root, r.path, r.offset, block[r.start:r.end]) {
			return false
		}
		copy(block[end:r.start], recipe)
		recipe = recipe[r.start-end:]
		end = r.end
	}
	copy(block[end:], recipe)
	return true
}

type blockReuse struct {
	root    *os.File
	indexes map[string]*manifest
	buf     []byte
}

func (r *blockReuse) receive(ctx context.Context, l updateLink, out io.Writer, f transferFile) error {
	slug, file, _ := strings.Cut(f.name, "/")
	m := r.indexes[slug]
	digest, err := hex.DecodeString(strings.TrimSuffix(file, ".ctw"))
	if err != nil || len(digest) != sha256.Size || m == nil {
		return errors.New("reuse requires a signed component index")
	}
	var part componentPart
	for _, p := range m.parts {
		if p.hash == [32]byte(digest) {
			part = p
			break
		}
	}
	if part.size == 0 || uint64(17+part.size) != f.size {
		return errors.New("block absent from signed index")
	}
	var recipe bytes.Buffer
	if _, err = l.inflate(ctx, &recipe, f, 512<<10); err != nil {
		return err
	}
	if r.buf == nil {
		r.buf = make([]byte, blockSize+17)
	}
	data := r.buf[:part.size+17]
	if rebuildBlock(ctx, r.root, recipe.Bytes(), data[17:]) && sha256.Sum256(data[17:]) == part.hash {
		copy(data, "DMBLK003")
		data[8] = m.signed[8]
		binary.LittleEndian.PutUint64(data[9:], m.version)
		_, err := out.Write(data)
		return err
	}
	if err := ctx.Err(); err != nil {
		return err
	}
	// Retry only the very same signed block, once, with real bytes.
	if _, err := fmt.Fprintln(l.writer, "MISS"); err != nil {
		return err
	}
	fields, err := l.command(l.idle)
	if err != nil {
		return err
	}
	retry, err := parseTransfer(fields)
	if err != nil || retry.reuse || retry.name != f.name || retry.size != f.size {
		return errors.New("expected replacement data for the same block")
	}
	return l.receiveFile(ctx, out, retry)
}
