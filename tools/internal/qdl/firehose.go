// SPDX-License-Identifier: BSD-3-Clause
// Copyright (c) 2016-2017, Linaro Ltd.
// Copyright (c) Qualcomm Technologies, Inc. and/or its subsidiaries.
// Copyright (c) 2026, Cybertwip contributors.

package qdl

import (
	"bytes"
	"context"
	"crypto/sha256"
	"encoding/binary"
	"encoding/hex"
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
	// ReadMode is "standard" (or empty) for an initial raw-mode ACK, or
	// "direct" for legacy programmers that send sector bytes immediately.
	// Both modes require a final non-raw ACK after the exact byte count.
	ReadMode string
	Timeout  time.Duration
	// RawWriteTimeout applies to one negotiated data payload, never to the
	// entire image. Zero uses Timeout. MaxProgramSectors bounds each numeric
	// program command, with a final ACK required before the next range.
	RawWriteTimeout   time.Duration
	MaxProgramSectors uint64
	Logf              func(string, ...any)
	Progress          func(label string, done, total uint64)
}

// Firehose is a sequential protocol session. It is not safe for concurrent use.
type Firehose struct {
	w          wire
	opts       FirehoseOptions
	payload    int
	configured bool
	logs       []string
	documents  uint64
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
	if opts.RawWriteTimeout <= 0 {
		opts.RawWriteTimeout = opts.Timeout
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
	// Qualcomm's older programmers implement a small XML command parser.
	// Match upstream qdl's empty libxml2 command element exactly: <name/>.
	// encoding/xml otherwise emits <name></name>; avoid depending on legacy
	// parsers dispatching that alternative form. Escaping stays encoder-managed.
	closing := []byte("></" + name + "></data>")
	if !bytes.HasSuffix(buf.Bytes(), closing) {
		return errors.New("internal Firehose XML envelope mismatch")
	}
	buf.Truncate(buf.Len() - len(closing))
	buf.WriteString("/></data>\n")
	if f.opts.Logf != nil {
		f.opts.Logf("Firehose TX %s", strings.ReplaceAll(strings.TrimSpace(buf.String()), "\n", ""))
	}
	return f.w.write(ctx, buf.Bytes())
}

func (f *Firehose) nextDocument(ctx context.Context) ([]byte, error) {
	for {
		f.w.pending = bytes.TrimLeft(f.w.pending, "\x00 \r\n\t")
		if len(f.w.pending) >= 8 && f.w.pending[0] != '<' {
			command := binary.LittleEndian.Uint32(f.w.pending)
			length := binary.LittleEndian.Uint32(f.w.pending[4:])
			if command >= 1 && command <= 0x16 && length >= 8 && length <= 4096 && length%4 == 0 {
				return nil, f.unexpectedSahara(ctx, command, length)
			}
		}
		if end := bytes.Index(f.w.pending, []byte("</data>")); end >= 0 {
			end += len("</data>")
			doc := append([]byte(nil), f.w.pending[:end]...)
			f.w.pending = f.w.pending[end:]
			f.documents++
			if f.opts.Logf != nil {
				f.opts.Logf("Firehose RX %s", strings.ReplaceAll(strings.TrimSpace(string(doc)), "\n", ""))
			}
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

// A Sahara reply is a protocol-state error, even if its body is fragmented or
// never arrives. Do not wrap a body-read timeout: startup/configure deliberately
// tolerate silence, but must never retry after recognizing a Sahara header.
func (f *Firehose) unexpectedSahara(ctx context.Context, command, length uint32) error {
	for len(f.w.pending) < int(length) {
		if err := f.w.readMore(ctx); err != nil && len(f.w.pending) < int(length) {
			return fmt.Errorf("target returned Sahara packet 0x%x (length %d) while awaiting Firehose; incomplete packet: received %d of %d bytes (%v); programmer startup is not confirmed", command, length, len(f.w.pending), length, err)
		}
	}
	packet := f.w.pending[:length]
	if f.opts.Logf != nil {
		prefix := packet
		if len(prefix) > 64 {
			prefix = prefix[:64]
		}
		f.opts.Logf("Sahara RX while awaiting Firehose: command=0x%x length=%d packet-prefix=%x", command, length, prefix)
	}
	detail := ""
	if command == saharaEndImage && length == 16 {
		imageID := binary.LittleEndian.Uint32(packet[8:12])
		status := binary.LittleEndian.Uint32(packet[12:16])
		detail = fmt.Sprintf("; END_OF_IMAGE image=%d status=0x%02x (%s)", imageID, status, saharaStatus(status))
	}
	return fmt.Errorf("target returned Sahara packet 0x%x (length %d)%s while awaiting Firehose; programmer startup is not confirmed; restart the target into fresh EDL before uploading its matching programmer", command, length, detail)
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
			lower := strings.ToLower(message)
			if strings.Contains(lower, "vip is enabled, receiving the signed table") || strings.Contains(lower, "validation is enabled.") ||
				strings.Contains(lower, "expecting digital signature") ||
				(strings.Contains(lower, "xml") && strings.Contains(lower, "not validated")) {
				return nil, errors.New("programmer reports signed Firehose validation/VIP mode; this core port cannot provide its required signed digest table")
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
	return f.receiveResponse(ctx, true)
}

func (f *Firehose) receiveResponse(ctx context.Context, drain bool) (*firehoseResponse, error) {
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
		if !r.rawmode && drain {
			if err := f.drainLogs(responseCtx, nil); err != nil {
				return nil, err
			}
		}
		return r, nil
	}
	return nil, errors.New("Firehose response log limit exceeded")
}

// Some old programmers emit logs after ACK and block later OUT transfers until
// the host consumes them. A short bounded drain preserves this upstream quirk.
func (f *Firehose) drainLogs(ctx context.Context, repeated *firehoseResponse) error {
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
			// A configure probe can race programmer startup. Identical replies
			// for repeated configure commands are drained before any storage
			// command. Conflicting or raw-mode responses remain fatal.
			if repeated != nil && !r.rawmode && sameResponse(r, repeated) {
				continue
			}
			return errors.New("unsolicited extra Firehose response after ACK")
		}
	}
	return errors.New("Firehose trailing log limit exceeded")
}

func sameResponse(a, b *firehoseResponse) bool {
	if a.ack != b.ack || a.rawmode != b.rawmode || len(a.attrs) != len(b.attrs) {
		return false
	}
	for key, value := range a.attrs {
		if b.attrs[key] != value {
			return false
		}
	}
	return true
}

// Consume unsolicited startup logs before the first OUT command. A short quiet
// interval is only a transport drain; it is never evidence that Firehose booted.
func (f *Firehose) drainStartup(ctx context.Context) error {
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
			return err
		}
		r, err := f.parseDocument(doc)
		if err != nil {
			return err
		}
		if r != nil && r.rawmode {
			return errors.New("programmer is already in raw-transfer mode; cannot safely send configure")
		}
		if r != nil && f.opts.Logf != nil {
			f.opts.Logf("Discarding unsolicited startup response; configure still requires its own ACK")
		}
	}
	return errors.New("Firehose startup log limit exceeded")
}

func (f *Firehose) configureTimeout(err error, attempts int) error {
	detail := "no bytes received; Sahara completion alone does not confirm Firehose startup"
	if f.w.readBytes != 0 {
		detail = fmt.Sprintf("received %d bytes and %d XML documents", f.w.readBytes, f.documents)
	}
	if len(f.logs) != 0 {
		detail += "; last logs: " + strings.Join(f.logs, "; ")
	}
	if len(f.w.pending) != 0 {
		prefix := f.w.pending
		if len(prefix) > 48 {
			prefix = prefix[:48]
		}
		detail += fmt.Sprintf("; incomplete response prefix=%x", prefix)
	}
	return fmt.Errorf("no Firehose configure ACK after %d bounded configure attempts (%s): %w", attempts, detail, err)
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
	configureCtx, cancel := context.WithTimeout(ctx, f.w.duration())
	defer cancel()
	if err := f.drainStartup(configureCtx); err != nil {
		if errors.Is(err, context.DeadlineExceeded) {
			return f.configureTimeout(err, 0)
		}
		return fmt.Errorf("Firehose startup: %w", err)
	}
	f.configured = false
	for negotiations := 0; negotiations < 4; negotiations++ {
		var r *firehoseResponse
		var err error
		attempts := 0
		for {
			if err := configureCtx.Err(); err != nil {
				return f.configureTimeout(err, attempts)
			}
			attempts++
			probeStart := time.Now()
			previousBytes, previousDocuments := f.w.readBytes, f.documents
			if err := f.send(configureCtx, "configure", map[string]string{
				"MemoryName": f.opts.MemoryName, "MaxPayloadSizeToTargetInBytes": strconv.Itoa(requested),
				"Verbose": "0", "ZlpAwareHost": "1", "SkipStorageInit": "0",
			}); err != nil {
				return err
			}
			// Match qdl's bounded configure probes during the Sahara-to-
			// Firehose handoff. No flash/read/reset command is retried here.
			probeCtx, stopProbe := context.WithTimeout(configureCtx, 250*time.Millisecond)
			r, err = f.receiveResponse(probeCtx, false)
			stopProbe()
			if err == nil {
				break
			}
			if !errors.Is(err, context.DeadlineExceeded) {
				return err
			}
			if configureCtx.Err() != nil {
				return f.configureTimeout(configureCtx.Err(), attempts)
			}
			if f.w.readBytes != previousBytes || f.documents != previousDocuments ||
				len(bytes.Trim(f.w.pending, "\x00 \r\n\t")) != 0 {
				// Storage initialization can produce logs or a fragmented ACK
				// before completing. Once the programmer is answering, wait
				// for this command under the overall deadline instead of
				// queueing duplicate commands and late ACKs behind it.
				if f.opts.Logf != nil {
					f.opts.Logf("Firehose response is in progress; waiting for the same configure ACK without resending")
				}
				r, err = f.receiveResponse(configureCtx, false)
				if err != nil {
					if errors.Is(err, context.DeadlineExceeded) {
						return f.configureTimeout(err, attempts)
					}
					return err
				}
				break
			}
			// A mock/stream may report an early timeout; avoid a busy loop.
			if remaining := 250*time.Millisecond - time.Since(probeStart); remaining > 0 {
				timer := time.NewTimer(remaining)
				select {
				case <-configureCtx.Done():
					timer.Stop()
					return f.configureTimeout(configureCtx.Err(), attempts)
				case <-timer.C:
				}
			}
			if f.opts.Logf != nil {
				f.opts.Logf("No configure response yet; retrying the startup configure probe")
			}
		}
		if r.rawmode {
			return errors.New("configure unexpectedly entered raw mode")
		}
		var repeated *firehoseResponse
		if attempts > 1 {
			repeated = r
		}
		if err := f.drainLogs(configureCtx, repeated); err != nil {
			return err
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
	total := op.NumSectors * op.SectorSize
	chunkSize := f.payload - f.payload%int(op.SectorSize)
	buf := make([]byte, chunkSize)
	// Keep the validated operation and source offsets intact. Only numeric
	// destinations can be advanced without evaluating device expressions.
	start, numeric := numericSector(op.StartSector)
	limit := op.NumSectors
	if numeric && f.opts.MaxProgramSectors > 0 {
		limit = min(limit, f.opts.MaxProgramSectors)
	}
	a := opAttrs(op)
	for first := uint64(0); first < op.NumSectors; {
		if err := ctx.Err(); err != nil {
			return err
		}
		count := min(limit, op.NumSectors-first)
		if first != 0 {
			a["start_sector"] = strconv.FormatUint(start+first, 10)
		}
		a["num_partition_sectors"] = strconv.FormatUint(count, 10)
		if err := f.send(ctx, "program", a); err != nil {
			return fmt.Errorf("send program at sector %s: %w", a["start_sector"], err)
		}
		if err := f.requireACK(ctx, true); err != nil {
			return fmt.Errorf("enter raw mode at sector %s: %w", a["start_sector"], err)
		}
		begin, end := first*op.SectorSize, (first+count)*op.SectorSize
		if err := f.writeProgramRange(ctx, op, file, buf, begin, end); err != nil {
			return fmt.Errorf("program at sector %s (%d bytes previously acknowledged): %w", a["start_sector"], begin, err)
		}
		if f.opts.Progress != nil {
			f.opts.Progress(op.Label, end, total)
		}
		first += count
	}
	return nil
}

func (f *Firehose) writeProgramRange(ctx context.Context, op Operation, file *os.File, buf []byte, begin, end uint64) error {
	total := op.NumSectors * op.SectorSize
	for done := begin; done < end; {
		n := min(uint64(len(buf)), end-done)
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
		sent, err := f.w.writeTimed(ctx, buf[:n], f.opts.RawWriteTimeout)
		if err != nil {
			return fmt.Errorf("raw program transfer after sending %d of %d bytes: %w", done+uint64(sent), total, err)
		}
		done += n
		if f.opts.Progress != nil && done < end {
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
	if err := f.requireACK(ctx, false); err != nil {
		return fmt.Errorf("final program acknowledgment at %d of %d bytes: %w", end, total, err)
	}
	return nil
}

// Read retrieves an explicit block range. Standard mode expects the initial
// raw-mode ACK; direct mode starts with opaque sector bytes immediately. Never
// infer this mode from disk contents: a sector can contain valid-looking XML.
// Both modes require a final ACK before reporting successful completion.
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
	switch f.opts.ReadMode {
	case "", "standard":
	case "direct":
		// Configure may have left a fragmented trailing control document.
		// Do not mistake it for sector data. Only known pre-command XML
		// padding may be discarded; after send, every byte is disk data.
		if len(bytes.Trim(f.w.pending, "\x00 \r\n\t")) != 0 {
			return errors.New("direct read cannot start with an incomplete control response pending; reconnect and configure again")
		}
		f.w.pending = nil
	default:
		return fmt.Errorf("invalid read mode %q; expected standard or direct", f.opts.ReadMode)
	}
	op := Operation{SectorSize: sectorSize, PhysicalPartition: physical, StartSector: strconv.FormatUint(startSector, 10)}
	a := opAttrs(op)
	a["num_partition_sectors"] = strconv.FormatUint(numSectors, 10)
	if err := f.send(ctx, "read", a); err != nil {
		return err
	}
	if f.opts.ReadMode == "direct" {
		if f.opts.Logf != nil {
			f.opts.Logf("Firehose direct read: receiving exactly %d raw bytes before the final ACK", total)
		}
	} else {
		if err := f.requireACK(ctx, true); err != nil {
			return err
		}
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
		if f.opts.Progress != nil && done < total {
			f.opts.Progress("read", done, total)
		}
	}
	if err := f.requireACK(ctx, false); err != nil {
		return fmt.Errorf("read final acknowledgment after %d bytes: %w", total, err)
	}
	if f.opts.Progress != nil {
		f.opts.Progress("read", total, total)
	}
	return nil
}

// Reset requests a target reboot and requires a positive response first.
func (f *Firehose) Reset(ctx context.Context) error {
	if err := f.send(ctx, "power", map[string]string{"value": "reset"}); err != nil {
		return err
	}
	return f.requireACK(ctx, false)
}

// ErrDigestUnsupported means the programmer finished the command without
// providing a usable digest. A transport/protocol failure is not this error:
// the caller must not issue a fallback read on an uncertain session.
var ErrDigestUnsupported = errors.New("programmer did not return a SHA-256 digest")

// Digest asks a configured Firehose programmer to hash a physical storage
// range without transferring its bytes to the host. Wire format follows
// Qualcomm QDL's getsha256digest command.
func (f *Firehose) Digest(ctx context.Context, partition uint32, start, sectors, sectorSize uint64) ([sha256.Size]byte, error) {
	var result [sha256.Size]byte
	if !f.configured || sectors == 0 || start > math.MaxUint64-sectors || (sectorSize != 512 && sectorSize != 4096) {
		return result, errors.New("invalid Firehose digest range")
	}
	// Remove previous-operation logs. receive() also drains trailing logs, as
	// older Firehose programmers may put the digest after the ACK.
	f.logs = nil
	if err := f.send(ctx, "getsha256digest", map[string]string{
		"SECTOR_SIZE_IN_BYTES":      strconv.FormatUint(sectorSize, 10),
		"num_partition_sectors":     strconv.FormatUint(sectors, 10),
		"physical_partition_number": strconv.FormatUint(uint64(partition), 10),
		"start_sector":              strconv.FormatUint(start, 10),
	}); err != nil {
		return result, err
	}
	r, err := f.receive(ctx)
	if err != nil {
		return result, err
	}
	if r.rawmode {
		return result, errors.New("unexpected raw mode for Firehose digest")
	}
	if !r.ack {
		return result, ErrDigestUnsupported
	}
	found := false
	add := func(hexDigest string) error {
		var candidate [sha256.Size]byte
		n, err := hex.Decode(candidate[:], []byte(hexDigest))
		if err != nil || n != sha256.Size {
			return errors.New("invalid Firehose digest")
		}
		if found && candidate != result {
			return errors.New("conflicting Firehose digests in one response")
		}
		result, found = candidate, true
		return nil
	}
	for _, key := range []string{"Digest", "SHA256", "sha256"} {
		if value, ok := r.attrs[key]; ok {
			value = strings.TrimSpace(value)
			if len(value) != 2*sha256.Size {
				return result, errors.New("invalid Firehose digest length")
			}
			if err := add(value); err != nil {
				return result, err
			}
		}
	}
	for _, message := range f.logs {
		for _, token := range strings.FieldsFunc(message, func(c rune) bool {
			return !(c >= '0' && c <= '9' || c >= 'A' && c <= 'F' || c >= 'a' && c <= 'f')
		}) {
			if len(token) == 2*sha256.Size {
				if err := add(token); err != nil {
					return result, err
				}
			}
		}
	}
	if !found {
		return result, ErrDigestUnsupported
	}
	return result, nil
}
