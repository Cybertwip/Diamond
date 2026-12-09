// SPDX-License-Identifier: BSD-3-Clause
// Copyright (c) 2026, Cybertwip contributors.

package qdl

import (
	"bytes"
	"context"
	"crypto/sha256"
	_ "embed"
	"encoding/binary"
	"encoding/hex"
	"encoding/json"
	"encoding/xml"
	"errors"
	"fmt"
	"io"
	"strconv"
	"strings"
	"time"
)

// This is an immutable, compiled diagnostic profile for one captured Alcatel
// kernel. It is also consumed by the offline decoder. There is deliberately no
// public memory-read operation, configurable address, size, or profile path.
//
//go:embed pixi7_printk_profile.json
var pixi7PrintkProfileJSON []byte

const (
	pixi7PrintkProfileID = "alcatel-9006w-r15-mac-6.12.121-fd44dfa96985"
	pixi7PrintkMaxFile   = 409600
	pixi7PrintkMaxTotal  = 541276
	pixi7PeekBatch       = 51
	pixi7PeekMaxXML      = 4096
)

type pixi7PrintkRange struct {
	Filename string `json:"filename"`
	Address  uint64 `json:"physical_address"`
	Size     int    `json:"size_bytes"`
}

type pixi7PrintkProfile struct {
	Schema       string `json:"schema"`
	ID           string `json:"profile_id"`
	Architecture struct {
		Endianness   string `json:"endianness"`
		WordBytes    uint32 `json:"word_bytes"`
		PageOffset   uint32 `json:"page_offset"`
		PhysicalBase uint32 `json:"physical_base"`
	} `json:"architecture"`
	Fingerprint struct {
		pixi7PrintkRange
		SHA256 string `json:"sha256"`
	} `json:"fingerprint"`
	Ranges   []pixi7PrintkRange `json:"ranges"`
	Repeated []struct {
		Filename string `json:"filename"`
		RepeatOf string `json:"repeat_of"`
	} `json:"repeated_ranges"`
	Expected struct {
		PRB           uint32 `json:"prb"`
		LogBufLen     uint32 `json:"log_buf_len"`
		LogBuf        uint32 `json:"log_buf"`
		DescCountBits uint32 `json:"desc_count_bits"`
		Descs         uint32 `json:"descs"`
		Infos         uint32 `json:"infos"`
		TextSizeBits  uint32 `json:"text_size_bits"`
		TextData      uint32 `json:"text_data"`
	} `json:"expected"`
	Layout struct {
		DescriptorBytes uint32 `json:"descriptor_bytes"`
		InfoBytes       uint32 `json:"info_bytes"`
		DescriptorCount uint32 `json:"descriptor_count"`
		TextBytes       uint32 `json:"text_bytes"`
		InfoArrayBytes  uint32 `json:"info_array_bytes"`
		IDMask          uint32 `json:"descriptor_id_mask"`
		StateShift      uint32 `json:"descriptor_state_shift"`
	} `json:"layout"`
}

func loadPixi7PrintkProfile() (pixi7PrintkProfile, error) {
	var p pixi7PrintkProfile
	if err := json.Unmarshal(pixi7PrintkProfileJSON, &p); err != nil {
		return p, fmt.Errorf("invalid compiled Pixi7 diagnostic profile: %w", err)
	}
	fail := func() (pixi7PrintkProfile, error) {
		return p, errors.New("inconsistent compiled Pixi7 diagnostic profile")
	}
	if p.Schema != "diamond.alcatel.printk-profile.v1" || p.ID != pixi7PrintkProfileID ||
		p.Architecture.Endianness != "little" || p.Architecture.WordBytes != 4 ||
		p.Architecture.PageOffset != 0xc0000000 || p.Architecture.PhysicalBase != 0x80000000 ||
		p.Fingerprint.Filename != "fingerprint.bin" || p.Fingerprint.Size != 492 ||
		len(p.Ranges) != 5 || len(p.Repeated) != 3 {
		return fail()
	}
	if digest, err := hex.DecodeString(p.Fingerprint.SHA256); err != nil || len(digest) != sha256.Size {
		return fail()
	}
	want := []string{"prb.bin", "length.bin", "ring.bin", "records.bin", "text.bin"}
	total := p.Fingerprint.Size
	for i, r := range p.Ranges {
		if r.Filename != want[i] || r.Size <= 0 || r.Size > pixi7PrintkMaxFile {
			return fail()
		}
		total += r.Size
	}
	for i, r := range p.Repeated {
		if r.RepeatOf != want[i] || r.Filename != strings.TrimSuffix(want[i], ".bin")+"-after.bin" {
			return fail()
		}
		total += p.Ranges[i].Size
	}
	if total != pixi7PrintkMaxTotal || p.Ranges[0].Size != 4 || p.Ranges[1].Size != 4 || p.Ranges[2].Size != 48 ||
		p.Expected.DescCountBits != 12 || p.Layout.DescriptorCount != 4096 ||
		p.Layout.DescriptorBytes != 12 || p.Layout.InfoBytes != 88 || p.Layout.InfoArrayBytes != 360448 ||
		p.Layout.TextBytes != 131072 || p.Expected.LogBufLen != p.Layout.TextBytes || p.Expected.TextSizeBits != 17 ||
		p.Layout.IDMask != 0x3fffffff || p.Layout.StateShift != 30 ||
		p.Ranges[3].Size != int(p.Layout.InfoArrayBytes+p.Layout.DescriptorBytes*p.Layout.DescriptorCount) ||
		p.Ranges[4].Size != int(p.Layout.TextBytes) {
		return fail()
	}
	physical := func(v uint32) uint64 {
		return uint64(v-p.Architecture.PageOffset) + uint64(p.Architecture.PhysicalBase)
	}
	if physical(p.Expected.PRB) != p.Ranges[2].Address+4 ||
		physical(p.Expected.Infos) != p.Ranges[3].Address ||
		physical(p.Expected.Descs) != p.Ranges[3].Address+uint64(p.Layout.InfoArrayBytes) ||
		p.Expected.TextData != p.Expected.LogBuf || physical(p.Expected.TextData) != p.Ranges[4].Address {
		return fail()
	}
	// The fixed reads are all inside this installed kernel's proven text/BSS
	// span. These bounds never authorize a scan or a caller-selected subrange.
	for _, r := range append([]pixi7PrintkRange{p.Fingerprint.pixi7PrintkRange}, p.Ranges...) {
		if r.Address < 0x80008000 || r.Address > 0x8081aba0 || uint64(r.Size) > 0x8081aba0-r.Address {
			return fail()
		}
	}
	return p, nil
}

func (p pixi7PrintkProfile) namedRange(name string) (pixi7PrintkRange, error) {
	if name == p.Fingerprint.Filename {
		return p.Fingerprint.pixi7PrintkRange, nil
	}
	lookup := name
	for _, r := range p.Repeated {
		if name == r.Filename {
			lookup = r.RepeatOf
			break
		}
	}
	for _, r := range p.Ranges {
		if lookup == r.Filename {
			r.Filename = name
			return r, nil
		}
	}
	return pixi7PrintkRange{}, errors.New("unknown fixed Pixi7 diagnostic range")
}

// ReadPixi7Printk reads only the compiled profile's retained diagnostic bytes.
// A fingerprint and three small metadata gates precede the fixed log buffers.
// No changed pointer is followed. Repeated controls must match exactly.
// Each callback receives one complete ACK-terminated file; on failure, earlier
// completed files remain useful evidence, but no successful snapshot is claimed.
func (f *Firehose) ReadPixi7Printk(ctx context.Context, save func(string, []byte) error) error {
	if !f.configured || f.opts.MemoryName != "emmc" {
		return errors.New("Pixi7 diagnostics require the configured OEM eMMC session")
	}
	if save == nil {
		return errors.New("missing Pixi7 diagnostic output callback")
	}
	p, err := loadPixi7PrintkProfile()
	if err != nil {
		return err
	}
	return f.readPixi7Printk(ctx, p, save)
}

// The profile is internal and always loaded from the embedded fixed data above.
// A separate helper allows synthetic transcript tests without shipping captured
// code bytes as fixtures. Neither profile nor range selection is a public API.
func (f *Firehose) readPixi7Printk(ctx context.Context, p pixi7PrintkProfile, save func(string, []byte) error) error {
	ctx, cancel := context.WithTimeout(ctx, 180*time.Second)
	defer cancel()
	completed := make(map[string][]byte)
	read := func(name string) ([]byte, error) {
		if err := ctx.Err(); err != nil {
			return nil, err
		}
		data, err := f.readPixi7Range(ctx, p, name)
		if err != nil {
			return nil, fmt.Errorf("Pixi7 %s: %w", name, err)
		}
		if err := save(name, data); err != nil {
			return nil, fmt.Errorf("save Pixi7 %s: %w", name, err)
		}
		completed[name] = data
		return data, nil
	}
	fingerprint, err := read("fingerprint.bin")
	if err != nil {
		return err
	}
	digest := sha256.Sum256(fingerprint)
	if hex.EncodeToString(digest[:]) != p.Fingerprint.SHA256 {
		return errors.New("retained kernel fingerprint does not match the fixed Pixi7 profile; no log buffers were read")
	}
	for _, name := range []string{"prb.bin", "length.bin", "ring.bin"} {
		data, err := read(name)
		if err != nil {
			return err
		}
		if err := validatePixi7Control(p, name, data); err != nil {
			return fmt.Errorf("Pixi7 %s: %w; no log buffers were read", name, err)
		}
	}
	for _, name := range []string{"records.bin", "text.bin"} {
		if _, err := read(name); err != nil {
			return err
		}
	}
	for _, repeat := range p.Repeated {
		data, err := read(repeat.Filename)
		if err != nil {
			return err
		}
		if !bytes.Equal(data, completed[repeat.RepeatOf]) {
			return errors.New("retained Pixi7 diagnostic controls changed during capture; snapshot is not consistent")
		}
	}
	return ctx.Err()
}

func validatePixi7Control(p pixi7PrintkProfile, name string, data []byte) error {
	r, err := p.namedRange(name)
	if err != nil || len(data) != r.Size {
		return errors.New("invalid fixed diagnostic control size")
	}
	u32 := func(offset int) uint32 { return binary.LittleEndian.Uint32(data[offset : offset+4]) }
	switch name {
	case "prb.bin":
		if u32(0) != p.Expected.PRB {
			return errors.New("printk ring pointer changed; dynamic pointers are not followed")
		}
	case "length.bin":
		if u32(0) != p.Expected.LogBufLen {
			return errors.New("printk buffer length differs from the fixed profile")
		}
	case "ring.bin":
		for offset, want := range map[int]uint32{
			0: p.Expected.LogBuf, 4: p.Expected.DescCountBits, 8: p.Expected.Descs,
			12: p.Expected.Infos, 28: p.Expected.TextSizeBits, 32: p.Expected.TextData,
		} {
			if u32(offset) != want {
				return errors.New("printk storage pointers or sizes differ from the fixed profile")
			}
		}
		head, tail := u32(16), u32(20)
		if head > p.Layout.IDMask || tail > p.Layout.IDMask || ((head-tail)&p.Layout.IDMask)+1 > p.Layout.DescriptorCount {
			return errors.New("printk descriptor IDs are outside the fixed ring")
		}
		textHead, textTail := u32(36), u32(40)
		if textHead%4 != 0 || textTail%4 != 0 || textHead-textTail > p.Layout.TextBytes {
			return errors.New("printk text positions are outside the fixed ring")
		}
	default:
		return errors.New("not a fixed Pixi7 control")
	}
	return nil
}

type pixi7PeekElement struct {
	XMLName  xml.Name
	Attrs    []xml.Attr         `xml:",any,attr"`
	Text     string             `xml:",chardata"`
	Children []pixi7PeekElement `xml:",any"`
}

// readPixi7Range can select only a name in the compiled profile. The matching
// OEM loader implements peek as a bounded sequence of log-value hex tokens,
// followed by a non-raw ACK. No generic memory-read command is exposed.
func (f *Firehose) readPixi7Range(ctx context.Context, p pixi7PrintkProfile, name string) (result []byte, resultErr error) {
	r, err := p.namedRange(name)
	if err != nil {
		return nil, err
	}
	if r.Size <= 0 || r.Size > pixi7PrintkMaxFile {
		return nil, errors.New("invalid fixed Pixi7 diagnostic size")
	}
	data := make([]byte, 0, r.Size)
	headerSeen, ackSeen := false, false
	documents, xmlBytes := 0, 0
	initialWireBytes := f.w.readBytes
	initialPendingBytes := len(f.w.pending)
	// Keep the operation and its strict success rules unchanged. On failure,
	// report only progress already observed during this request; no diagnostic
	// retry or additional device read is needed. The pending prefix is bounded
	// and hex-encoded so arbitrary target bytes cannot affect the terminal.
	defer func() {
		if resultErr == nil {
			return
		}
		prefix := f.w.pending
		if len(prefix) > 64 {
			prefix = prefix[:64]
		}
		resultErr = fmt.Errorf("%w [diagnostic progress: address_echo_accepted=%t ack_accepted=%t decoded_bytes=%d requested_bytes=%d xml_documents=%d xml_bytes=%d wire_bytes=%d initial_pending_bytes=%d pending_bytes=%d pending_prefix_hex=%s]",
			resultErr, headerSeen, ackSeen, len(data), r.Size, documents, xmlBytes,
			f.w.readBytes-initialWireBytes, initialPendingBytes, len(f.w.pending), hex.EncodeToString(prefix))
	}()
	nextDocument := func(readCtx context.Context) ([]byte, error) {
		doc, err := f.nextDocument(readCtx)
		if err == nil {
			documents++
			xmlBytes += len(doc)
		}
		return doc, err
	}
	responseCtx, cancel := context.WithTimeout(ctx, f.w.duration())
	defer cancel()
	if err := f.send(responseCtx, "peek", map[string]string{
		"address64": strconv.FormatUint(r.Address, 10), "SizeInBytes": strconv.Itoa(r.Size),
	}); err != nil {
		return nil, err
	}
	maxDocuments := (r.Size+pixi7PeekBatch-1)/pixi7PeekBatch + 2
	for documentIndex := 0; documentIndex < maxDocuments; documentIndex++ {
		doc, err := nextDocument(responseCtx)
		if err != nil {
			return nil, fmt.Errorf("diagnostic response: %w", err)
		}
		if len(doc) > pixi7PeekMaxXML || xmlBytes > r.Size*12+8192 {
			return nil, errors.New("diagnostic XML byte limit exceeded")
		}
		var root pixi7PeekElement
		if err := xml.Unmarshal(doc, &root); err != nil {
			return nil, fmt.Errorf("invalid diagnostic XML: %w", err)
		}
		if root.XMLName.Local != "data" || root.XMLName.Space != "" || len(root.Attrs) != 0 ||
			strings.TrimSpace(root.Text) != "" || len(root.Children) == 0 {
			return nil, errors.New("unexpected diagnostic XML envelope")
		}
		for _, element := range root.Children {
			if ackSeen || element.XMLName.Space != "" || len(element.Children) != 0 || strings.TrimSpace(element.Text) != "" {
				return nil, errors.New("unexpected diagnostic XML element")
			}
			attrs, err := attrsOf(xmlElement{XMLName: element.XMLName, Attrs: element.Attrs})
			if err != nil {
				return nil, err
			}
			switch element.XMLName.Local {
			case "log":
				if len(attrs) != 1 {
					return nil, errors.New("unexpected diagnostic log attributes")
				}
				message, ok := attrs["value"]
				if !ok {
					return nil, errors.New("missing diagnostic log value")
				}
				fields := strings.Fields(message)
				if !headerSeen {
					if len(fields) != 3 || fields[0] != "Using" || fields[1] != "address" {
						return nil, errors.New("programmer did not confirm the fixed diagnostic address; unavailable or authorization required")
					}
					address, err := parsePixi7PeekAddress(fields[2])
					if err != nil || address != r.Address {
						return nil, errors.New("programmer diagnostic address differs from the fixed profile")
					}
					headerSeen = true
					continue
				}
				want := r.Size - len(data)
				if want > pixi7PeekBatch {
					want = pixi7PeekBatch
				}
				if want == 0 || len(fields) != want {
					return nil, errors.New("diagnostic hex byte count differs from the requested fixed range")
				}
				for _, field := range fields {
					if len(field) != 4 || (field[:2] != "0x" && field[:2] != "0X") {
						return nil, errors.New("malformed diagnostic hex token")
					}
					value, err := hex.DecodeString(field[2:])
					if err != nil {
						return nil, errors.New("malformed diagnostic hex token")
					}
					data = append(data, value[0])
				}
			case "response":
				if attrs["value"] == "NAK" {
					return nil, errors.New("OEM programmer rejected diagnostic peek (NAK); no alternative operation will be tried")
				}
				if attrs["value"] != "ACK" || len(attrs) > 2 || (attrs["rawmode"] != "" && attrs["rawmode"] != "false") {
					return nil, errors.New("unexpected diagnostic response or raw mode")
				}
				for key := range attrs {
					if key != "value" && key != "rawmode" {
						return nil, errors.New("unexpected diagnostic response attribute")
					}
				}
				if !headerSeen || len(data) != r.Size {
					return nil, errors.New("diagnostic ACK preceded the exact requested byte count")
				}
				ackSeen = true
			default:
				return nil, errors.New("unexpected diagnostic response element")
			}
		}
		if ackSeen {
			if err := f.finishPixi7Peek(responseCtx, nextDocument); err != nil {
				return nil, err
			}
			return data, nil
		}
	}
	return nil, errors.New("diagnostic response log limit exceeded")
}

func parsePixi7PeekAddress(text string) (uint64, error) {
	text = strings.TrimPrefix(strings.ToLower(text), "0x")
	if len(text) == 0 || len(text) > 16 || strings.IndexFunc(text, func(r rune) bool {
		return !(r >= '0' && r <= '9' || r >= 'a' && r <= 'f')
	}) >= 0 {
		return 0, errors.New("invalid diagnostic address echo")
	}
	return strconv.ParseUint(text, 16, 64)
}

func (f *Firehose) finishPixi7Peek(ctx context.Context, nextDocument func(context.Context) ([]byte, error)) error {
	// The observed OEM handler emits no logs after its final ACK. Consume the
	// normal XML padding, but reject every extra document or partial response.
	// This also prevents a stale response from acknowledging the next command.
	drainCtx, cancel := context.WithTimeout(ctx, 100*time.Millisecond)
	defer cancel()
	_, err := nextDocument(drainCtx)
	if ctx.Err() != nil {
		return ctx.Err()
	}
	if err != nil && len(bytes.Trim(f.w.pending, "\x00 \r\n\t")) == 0 &&
		(errors.Is(err, context.DeadlineExceeded) || errors.Is(err, io.EOF)) {
		return nil
	}
	if err != nil {
		return fmt.Errorf("unexpected trailing diagnostic response: %w", err)
	}
	return errors.New("unexpected extra diagnostic response after ACK")
}
