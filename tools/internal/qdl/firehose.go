// SPDX-License-Identifier: BSD-3-Clause
// Copyright (c) 2016-2017, Linaro Ltd.
// Copyright (c) Qualcomm Technologies, Inc. and/or its subsidiaries.
// Copyright (c) 2026, Cybertwip contributors.

package qdl

import (
	"bytes"
	"context"
	"encoding/binary"
	"encoding/xml"
	"errors"
	"fmt"
	"io"
	"math"
	"os"
	"sort"
	"strconv"
	"strings"
	"time"
)

// FirehoseOptions configures the block-storage programmer session. Progress
// reports bytes in the current operation, including final-sector padding.
type FirehoseOptions struct {
	MemoryName     string
	MaxPayloadSize int
	Timeout        time.Duration
	Logf           func(string, ...any)
	Progress       func(label string, done, total uint64)
}

// Firehose is a sequential protocol session. It is not safe for concurrent use.
type Firehose struct {
	w          wire
	opts       FirehoseOptions
	payload    int
	configured bool
	logs       []string
}

func NewFirehose(t Transport, opts FirehoseOptions) *Firehose {
	if opts.MemoryName == "" {
		opts.MemoryName = "emmc"
	}
	if opts.MaxPayloadSize == 0 {
		opts.MaxPayloadSize = 1024 * 1024
	}
	if opts.Timeout <= 0 {
		opts.Timeout = 30 * time.Second
	}
	return &Firehose{w: wire{t: t, timeout: opts.Timeout}, opts: opts}
}

type firehoseResponse struct {
	ack     bool
	rawmode bool
	attrs   map[string]string
}

func (f *Firehose) send(ctx context.Context, name string, attrs map[string]string) error {
	var buf bytes.Buffer
	buf.WriteString(xml.Header)
	enc := xml.NewEncoder(&buf)
	root := xml.StartElement{Name: xml.Name{Local: "data"}}
	node := xml.StartElement{Name: xml.Name{Local: name}}
	keys := make([]string, 0, len(attrs))
	for k := range attrs {
		keys = append(keys, k)
	}
	sort.Strings(keys)
	for _, k := range keys {
		node.Attr = append(node.Attr, xml.Attr{Name: xml.Name{Local: k}, Value: attrs[k]})
	}
	for _, token := range []xml.Token{root, node, node.End(), root.End()} {
		if err := enc.EncodeToken(token); err != nil {
			return err
		}
	}
	if err := enc.Flush(); err != nil {
		return err
	}
	if f.opts.Logf != nil {
		f.opts.Logf("Firehose %s", name)
	}
	return f.w.write(ctx, buf.Bytes())
}

func (f *Firehose) nextDocument(ctx context.Context) ([]byte, error) {
	for {
		f.w.pending = bytes.TrimLeft(f.w.pending, "\x00 \r\n\t")
		if end := bytes.Index(f.w.pending, []byte("</data>")); end >= 0 {
			end += len("</data>")
			doc := append([]byte(nil), f.w.pending[:end]...)
			f.w.pending = f.w.pending[end:]
			return doc, nil
		}
		if len(f.w.pending) > 1024*1024 {
			return nil, errors.New("Firehose XML message exceeds 1 MiB")
		}
		if err := f.w.readMore(ctx); err != nil {
			return nil, err
		}
	}
}

func (f *Firehose) parseDocument(doc []byte) (*firehoseResponse, error) {
	var root xmlElement
	if err := xml.Unmarshal(doc, &root); err != nil {
		return nil, fmt.Errorf("invalid Firehose XML: %w", err)
	}
	if root.XMLName.Local != "data" || root.XMLName.Space != "" {
		return nil, errors.New("Firehose response has no <data> root")
	}
	var response *firehoseResponse
	for _, e := range root.Children {
		if e.XMLName.Space != "" {
			return nil, errors.New("unexpected Firehose XML namespace")
		}
		a, err := attrsOf(e)
		if err != nil {
			return nil, err
		}
		switch e.XMLName.Local {
		case "log":
			message := a["value"]
			if f.opts.Logf != nil {
				f.opts.Logf("Firehose: %s", message)
			}
			f.logs = append(f.logs, message)
			if len(f.logs) > 8 {
				f.logs = f.logs[len(f.logs)-8:]
			}
		case "response":
			if response != nil {
				return nil, errors.New("multiple responses in one Firehose XML document")
			}
			if a["value"] != "ACK" && a["value"] != "NAK" {
				return nil, fmt.Errorf("invalid Firehose response value %q", a["value"])
			}
			if a["rawmode"] != "" && a["rawmode"] != "true" && a["rawmode"] != "false" {
				return nil, errors.New("invalid Firehose rawmode value")
			}
			response = &firehoseResponse{ack: a["value"] == "ACK", rawmode: a["rawmode"] == "true", attrs: a}
		default:
			return nil, fmt.Errorf("unexpected Firehose response element %q", e.XMLName.Local)
		}
	}
	return response, nil
}

func (f *Firehose) receive(ctx context.Context) (*firehoseResponse, error) {
	responseCtx, cancel := context.WithTimeout(ctx, f.w.duration())
	defer cancel()
	for messages := 0; messages < 10000; messages++ {
		doc, err := f.nextDocument(responseCtx)
		if err != nil {
			return nil, fmt.Errorf("Firehose response: %w", err)
		}
		r, err := f.parseDocument(doc)
		if err != nil {
			return nil, err
		}
		if r == nil {
			continue
		}
		if r.rawmode && f.w.lastReadEndedTransfer && len(bytes.Trim(f.w.pending, "\x00 \r\n\t")) == 0 {
			// libusb preserves the programmer's short-packet-delimited XML
			// transfer. Remove only its whitespace/NUL trailer. A byte stream
			// cannot disambiguate that trailer from raw bytes, so for stream
			// transports we preserve the remainder verbatim.
			f.w.pending = nil
		}
		if !r.rawmode {
			if err := f.drainLogs(responseCtx); err != nil {
				return nil, err
			}
		}
		return r, nil
	}
	return nil, errors.New("Firehose response log limit exceeded")
}

// Some old programmers emit logs after ACK and block later OUT transfers until
// the host consumes them. A short bounded drain preserves this upstream quirk.
func (f *Firehose) drainLogs(ctx context.Context) error {
	drainCtx, cancel := context.WithTimeout(ctx, 100*time.Millisecond)
	defer cancel()
	for messages := 0; messages < 10000; messages++ {
		doc, err := f.nextDocument(drainCtx)
		if err != nil {
			if ctx.Err() != nil {
				return ctx.Err()
			}
			if errors.Is(err, context.DeadlineExceeded) || errors.Is(err, io.EOF) {
				return nil
			}
			// A reset may disconnect immediately after a valid ACK. Preserve
			// that ACK, as upstream qdl does for transport failures here.
			if len(bytes.TrimSpace(f.w.pending)) == 0 {
				return nil
			}
			return err
		}
		r, err := f.parseDocument(doc)
		if err != nil {
			return err
		}
		if r != nil {
			return errors.New("unsolicited extra Firehose response after ACK")
		}
	}
	return errors.New("Firehose trailing log limit exceeded")
}

func (f *Firehose) requireACK(ctx context.Context, rawmode bool) error {
	r, err := f.receive(ctx)
	if err != nil {
		return err
	}
	if !r.ack {
		return fmt.Errorf("Firehose NAK: %s", strings.Join(f.logs, "; "))
	}
	if r.rawmode != rawmode {
		return fmt.Errorf("unexpected Firehose rawmode=%t (expected %t)", r.rawmode, rawmode)
	}
	return nil
}

// Configure negotiates the host-to-target payload size. NAK is only retried when
// the device explicitly proposes a smaller, valid size; other NAKs remain fatal.
func (f *Firehose) Configure(ctx context.Context) error {
	switch f.opts.MemoryName {
	case "emmc", "ufs", "nvme", "sata", "spinor":
	default:
		return fmt.Errorf("unsupported Firehose block storage %q", f.opts.MemoryName)
	}
	requested := f.opts.MaxPayloadSize
	if requested < 512 || requested > 16*1024*1024 || requested%512 != 0 {
		return errors.New("max payload must be a multiple of 512 between 512 bytes and 16 MiB")
	}
	for attempts := 0; attempts < 4; attempts++ {
		if err := f.send(ctx, "configure", map[string]string{
			"MemoryName": f.opts.MemoryName, "MaxPayloadSizeToTargetInBytes": strconv.Itoa(requested),
			"Verbose": "0", "ZlpAwareHost": "1", "SkipStorageInit": "0",
		}); err != nil {
			return err
		}
		r, err := f.receive(ctx)
		if err != nil {
			return err
		}
		if r.rawmode {
			return errors.New("configure unexpectedly entered raw mode")
		}
		proposed := requested
		if value, ok := r.attrs["MaxPayloadSizeToTargetInBytes"]; ok {
			n, err := strconv.ParseUint(value, 10, 32)
			if err != nil || n < 512 || n > 16*1024*1024 {
				return errors.New("invalid negotiated Firehose payload size")
			}
			proposed = int(n)
		}
		if !r.ack {
			if proposed >= requested {
				return fmt.Errorf("Firehose configure NAK: %s", strings.Join(f.logs, "; "))
			}
			requested = proposed - proposed%512
			continue
		}
		if proposed > requested {
			proposed = requested
		}
		if supported, ok := r.attrs["MaxPayloadSizeToTargetInBytesSupported"]; ok {
			n, err := strconv.ParseUint(supported, 10, 32)
			if err != nil || n < 512 || n > 16*1024*1024 {
				return errors.New("invalid supported Firehose payload size")
			}
			if int(n) < proposed {
				proposed = int(n)
			}
		}
		f.payload = proposed - proposed%512
		f.configured = true
		if f.opts.Logf != nil {
			f.opts.Logf("Firehose configured for %s, payload %d bytes", f.opts.MemoryName, f.payload)
		}
		return nil
	}
	return errors.New("Firehose payload negotiation did not converge")
}

func opAttrs(op Operation) map[string]string {
	return map[string]string{
		"SECTOR_SIZE_IN_BYTES":      strconv.FormatUint(op.SectorSize, 10),
		"physical_partition_number": strconv.FormatUint(uint64(op.PhysicalPartition), 10),
		"start_sector":              op.StartSector,
	}
}

// Execute sends a previously loaded and unchanged plan. Every source file is
// opened and checked before the first program/erase/patch command is sent.
func (f *Firehose) Execute(ctx context.Context, p *Plan) error {
	if err := p.Validate(); err != nil {
		return err
	}
	if !f.configured {
		return errors.New("Firehose is not configured")
	}
	files := make(map[string]*os.File)
	defer func() {
		for _, file := range files {
			file.Close()
		}
	}()
	for path, previous := range p.files {
		file, err := os.Open(path)
		if err != nil {
			return err
		}
		files[path] = file
		st, err := file.Stat()
		if err != nil {
			return err
		}
		if !os.SameFile(previous, st) || previous.Size() != st.Size() || !previous.ModTime().Equal(st.ModTime()) {
			return fmt.Errorf("image %s changed after preflight", path)
		}
	}
	for _, op := range p.Operations {
		if f.payload < int(op.SectorSize) {
			return fmt.Errorf("negotiated payload %d is smaller than sector size %d", f.payload, op.SectorSize)
		}
	}
	for i, op := range p.Operations {
		if err := ctx.Err(); err != nil {
			return err
		}
		var err error
		switch op.Kind {
		case "program":
			err = f.program(ctx, op, files[op.Filename])
		case "patch":
			a := opAttrs(op)
			a["filename"], a["byte_offset"], a["size_in_bytes"], a["value"] = "DISK", strconv.FormatUint(op.ByteOffset, 10), strconv.FormatUint(op.SizeInBytes, 10), op.Value
			err = f.send(ctx, "patch", a)
			if err == nil {
				err = f.requireACK(ctx, false)
			}
		case "erase":
			a := opAttrs(op)
			a["num_partition_sectors"] = strconv.FormatUint(op.NumSectors, 10)
			err = f.send(ctx, "erase", a)
			if err == nil {
				err = f.requireACK(ctx, false)
			}
		default:
			err = fmt.Errorf("unsupported operation %s", op.Kind)
		}
		if err != nil {
			return fmt.Errorf("operation %d (%s %s): %w", i+1, op.Kind, op.Label, err)
		}
	}
	return nil
}

func (f *Firehose) program(ctx context.Context, op Operation, file *os.File) error {
	if file == nil {
		return errors.New("program source was not opened during preflight")
	}
	a := opAttrs(op)
	a["num_partition_sectors"] = strconv.FormatUint(op.NumSectors, 10)
	if err := f.send(ctx, "program", a); err != nil {
		return err
	}
	if err := f.requireACK(ctx, true); err != nil {
		return err
	}
	total := op.NumSectors * op.SectorSize
	chunkSize := f.payload - f.payload%int(op.SectorSize)
	buf := make([]byte, chunkSize)
	for done := uint64(0); done < total; {
		n := uint64(len(buf))
		if n > total-done {
			n = total - done
		}
		if op.FillValue != nil {
			for i := 0; i < int(n); i += 4 {
				binary.LittleEndian.PutUint32(buf[i:], *op.FillValue)
			}
		} else {
			clear(buf[:n])
			dataN := n
			if done >= op.DataBytes {
				dataN = 0
			} else if dataN > op.DataBytes-done {
				dataN = op.DataBytes - done
			}
			if dataN > 0 {
				got, err := file.ReadAt(buf[:dataN], int64(op.FileOffset+done))
				if uint64(got) != dataN {
					return fmt.Errorf("source image became truncated: %w", io.ErrUnexpectedEOF)
				}
				if err != nil && !errors.Is(err, io.EOF) {
					return err
				}
			}
		}
		if err := f.w.write(ctx, buf[:n]); err != nil {
			return fmt.Errorf("raw program transfer: %w", err)
		}
		done += n
		if f.opts.Progress != nil {
			f.opts.Progress(op.Label, done, total)
		}
	}
	// Slow flash media may take longer than ordinary command exchanges to
	// report the final status. Preserve user cancellation during this wait.
	previous := f.w.timeout
	if f.w.timeout < 120*time.Second {
		f.w.timeout = 120 * time.Second
	}
	defer func() { f.w.timeout = previous }()
	return f.requireACK(ctx, false)
}

// Read retrieves an explicit block range, preserving binary bytes coalesced
// with the XML raw-mode ACK. It is useful for a user's own backup/verification.
func (f *Firehose) Read(ctx context.Context, physical uint32, startSector, numSectors, sectorSize uint64, out io.Writer) error {
	if !f.configured {
		return errors.New("Firehose is not configured")
	}
	if out == nil || physical > 255 || (sectorSize != 512 && sectorSize != 4096) || numSectors > math.MaxUint64-startSector {
		return errors.New("invalid read range or output writer")
	}
	total, err := checkedBytes(numSectors, sectorSize)
	if err != nil {
		return err
	}
	op := Operation{SectorSize: sectorSize, PhysicalPartition: physical, StartSector: strconv.FormatUint(startSector, 10)}
	a := opAttrs(op)
	a["num_partition_sectors"] = strconv.FormatUint(numSectors, 10)
	if err := f.send(ctx, "read", a); err != nil {
		return err
	}
	if err := f.requireACK(ctx, true); err != nil {
		return err
	}
	for done := uint64(0); done < total; {
		if len(f.w.pending) == 0 {
			if err := f.w.readMore(ctx); err != nil {
				return err
			}
		}
		n := uint64(len(f.w.pending))
		if n > total-done {
			n = total - done
		}
		written, err := out.Write(f.w.pending[:n])
		if err != nil {
			return err
		}
		if written != int(n) {
			return io.ErrShortWrite
		}
		f.w.pending = f.w.pending[n:]
		done += n
		if f.opts.Progress != nil {
			f.opts.Progress("read", done, total)
		}
	}
	return f.requireACK(ctx, false)
}

// Reset requests a target reboot and requires a positive response first.
func (f *Firehose) Reset(ctx context.Context) error {
	if err := f.send(ctx, "power", map[string]string{"value": "reset"}); err != nil {
		return err
	}
	return f.requireACK(ctx, false)
}
