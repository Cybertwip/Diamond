// SPDX-License-Identifier: BSD-3-Clause
package qdl

import (
	"bytes"
	"context"
	"crypto/sha256"
	"encoding/binary"
	"encoding/hex"
	"errors"
	"fmt"
	"io"
	"strconv"
	"strings"
	"testing"
	"time"
)

func pixi7TestProfile(t *testing.T) (pixi7PrintkProfile, map[string][]byte) {
	t.Helper()
	p, err := loadPixi7PrintkProfile()
	if err != nil {
		t.Fatal(err)
	}
	data := map[string][]byte{}
	data["fingerprint.bin"] = bytes.Repeat([]byte{0x53}, p.Fingerprint.Size)
	digest := sha256.Sum256(data["fingerprint.bin"])
	// The transport/state-machine fixture uses synthetic code bytes. The
	// exported API is separately checked against its real embedded digest.
	p.Fingerprint.SHA256 = hex.EncodeToString(digest[:])
	u32 := func(values ...uint32) []byte {
		b := make([]byte, 4*len(values))
		for i, value := range values {
			binary.LittleEndian.PutUint32(b[4*i:], value)
		}
		return b
	}
	data["prb.bin"] = u32(p.Expected.PRB)
	data["length.bin"] = u32(p.Expected.LogBufLen)
	data["ring.bin"] = u32(p.Expected.LogBuf, p.Expected.DescCountBits, p.Expected.Descs, p.Expected.Infos,
		3, 1, 42, p.Expected.TextSizeBits, p.Expected.TextData, 128, 0, 0)
	data["records.bin"] = bytes.Repeat([]byte{0x3c}, 409600)
	data["text.bin"] = bytes.Repeat([]byte{0xa5}, 131072)
	for _, repeat := range p.Repeated {
		data[repeat.Filename] = append([]byte(nil), data[repeat.RepeatOf]...)
	}
	return p, data
}

func pixi7PeekXML(r pixi7PrintkRange) []byte {
	return []byte(fmt.Sprintf("<?xml version=\"1.0\" encoding=\"UTF-8\"?>\n<data><peek SizeInBytes=\"%d\" address64=\"%d\"/></data>\n", r.Size, r.Address))
}

func pixi7PeekReply(r pixi7PrintkRange, data []byte) []byte {
	var result bytes.Buffer
	result.Write(xmlLog(fmt.Sprintf("Using address 0x%x", r.Address)))
	for start := 0; start < len(data); start += pixi7PeekBatch {
		end := start + pixi7PeekBatch
		if end > len(data) {
			end = len(data)
		}
		var line strings.Builder
		for _, b := range data[start:end] {
			fmt.Fprintf(&line, "0x%02X ", b)
		}
		result.Write(xmlLog(line.String()))
	}
	result.Write(xmlResponse(`value="ACK"`))
	return result.Bytes()
}

func pixi7Transcript(t *testing.T, p pixi7PrintkProfile, data map[string][]byte) *transcriptTransport {
	t.Helper()
	wire := &transcriptTransport{}
	for _, name := range []string{"fingerprint.bin", "prb.bin", "length.bin", "ring.bin", "records.bin", "text.bin", "prb-after.bin", "length-after.bin", "ring-after.bin"} {
		r, err := p.namedRange(name)
		if err != nil {
			t.Fatal(err)
		}
		wire.steps = append(wire.steps, transcriptStep{pixi7PeekXML(r), pixi7PeekReply(r, data[name])})
	}
	return wire
}

func TestPixi7PrintkFixedProfileAndCompleteTranscript(t *testing.T) {
	p, data := pixi7TestProfile(t)
	wire := pixi7Transcript(t, p, data)
	f := NewFirehose(wire, FirehoseOptions{})
	f.configured = true
	var saved []string
	total := 0
	err := f.readPixi7Printk(context.Background(), p, func(name string, content []byte) error {
		if !bytes.Equal(content, data[name]) {
			t.Fatalf("%s changed in transit", name)
		}
		saved = append(saved, name)
		total += len(content)
		return nil
	})
	if err != nil {
		t.Fatal(err)
	}
	wire.done(t)
	if len(saved) != 9 || total != pixi7PrintkMaxTotal {
		t.Fatalf("saved %d files / %d bytes", len(saved), total)
	}
	for _, forbidden := range []string{"<program", "<erase", "<patch", "<power", "<reset", "<read "} {
		if bytes.Contains(wire.written, []byte(forbidden)) {
			t.Fatalf("unexpected command %s", forbidden)
		}
	}
}

func TestPixi7PublicFingerprintGateStopsBeforeMetadata(t *testing.T) {
	p, data := pixi7TestProfile(t)
	wire := pixi7Transcript(t, p, data)
	f := NewFirehose(wire, FirehoseOptions{})
	f.configured = true
	saved := 0
	err := f.ReadPixi7Printk(context.Background(), func(name string, content []byte) error { saved++; return nil })
	if err == nil || !strings.Contains(err.Error(), "fingerprint") || wire.step != 1 || saved != 1 {
		t.Fatalf("err=%v steps=%d saved=%d", err, wire.step, saved)
	}
}

func TestPixi7MetadataGatesPrecedeBuffers(t *testing.T) {
	for _, test := range []struct {
		name, file string
		offset     int
		value      uint32
		steps      int
	}{
		{"changed-ring-pointer", "prb.bin", 0, 0xc0800000, 2},
		{"changed-length", "length.bin", 0, 262144, 3},
		{"changed-text-pointer", "ring.bin", 32, 0xc0800000, 4},
		{"descriptor-overflow", "ring.bin", 16, 0x40000000, 4},
		{"too-many-descriptors", "ring.bin", 16, 8192, 4},
		{"unaligned-text", "ring.bin", 36, 3, 4},
		{"text-overflow", "ring.bin", 36, 131076, 4},
	} {
		t.Run(test.name, func(t *testing.T) {
			p, data := pixi7TestProfile(t)
			binary.LittleEndian.PutUint32(data[test.file][test.offset:], test.value)
			wire := pixi7Transcript(t, p, data)
			f := NewFirehose(wire, FirehoseOptions{})
			var saved []string
			err := f.readPixi7Printk(context.Background(), p, func(name string, content []byte) error {
				saved = append(saved, name)
				return nil
			})
			if err == nil || wire.step != test.steps || len(saved) != test.steps {
				t.Fatalf("err=%v steps=%d saved=%v", err, wire.step, saved)
			}
			if bytes.Contains(wire.written, []byte(`SizeInBytes="409600"`)) || bytes.Contains(wire.written, []byte(`SizeInBytes="131072"`)) {
				t.Fatal("read a buffer after a failed control gate")
			}
		})
	}
}

func TestPixi7RepeatedControlMismatchAndSaveFailureStop(t *testing.T) {
	for _, name := range []string{"prb-after.bin", "length-after.bin", "ring-after.bin"} {
		t.Run(name, func(t *testing.T) {
			p, data := pixi7TestProfile(t)
			data[name][0] ^= 1
			wire := pixi7Transcript(t, p, data)
			f := NewFirehose(wire, FirehoseOptions{})
			saved := 0
			err := f.readPixi7Printk(context.Background(), p, func(string, []byte) error { saved++; return nil })
			want := map[string]int{"prb-after.bin": 7, "length-after.bin": 8, "ring-after.bin": 9}[name]
			if err == nil || !strings.Contains(err.Error(), "changed during capture") || wire.step != want || saved != want {
				t.Fatalf("err=%v steps=%d saved=%d", err, wire.step, saved)
			}
		})
	}
	p, data := pixi7TestProfile(t)
	wire := pixi7Transcript(t, p, data)
	f := NewFirehose(wire, FirehoseOptions{})
	err := f.readPixi7Printk(context.Background(), p, func(name string, content []byte) error {
		if name == "ring.bin" {
			return io.ErrClosedPipe
		}
		return nil
	})
	if !errors.Is(err, io.ErrClosedPipe) || wire.step != 4 {
		t.Fatalf("save failure err=%v steps=%d", err, wire.step)
	}
}

func TestPixi7PeekFragmentationAndCoalescedElements(t *testing.T) {
	p, _ := pixi7TestProfile(t)
	r, _ := p.namedRange("prb.bin")
	want := []byte{0, 0x20, 0x81, 0xff}
	for _, coalesced := range []bool{false, true} {
		t.Run(fmt.Sprint(coalesced), func(t *testing.T) {
			reply := pixi7PeekReply(r, want)
			if coalesced {
				reply = []byte(fmt.Sprintf(`<data><log value="Using address %08X"/><log value="0x00 0x20 0x81 0xFF "/><response value="ACK" rawmode="false"/></data>`, r.Address))
			}
			wire := &transcriptTransport{readLimit: 7, writeLimit: 5, steps: []transcriptStep{{pixi7PeekXML(r), reply}}}
			f := NewFirehose(wire, FirehoseOptions{})
			got, err := f.readPixi7Range(context.Background(), p, "prb.bin")
			if err != nil || !bytes.Equal(got, want) {
				t.Fatalf("got=%x err=%v", got, err)
			}
			wire.done(t)
		})
	}
}

func TestPixi7PeekRejectsMalformedNAKAuthRawmodeAndExtraData(t *testing.T) {
	p, _ := pixi7TestProfile(t)
	r, _ := p.namedRange("prb.bin")
	header := xmlLog(fmt.Sprintf("Using address 0x%x", r.Address))
	data := xmlLog("0x01 0x02 0x03 0x04 ")
	ack := xmlResponse(`value="ACK"`)
	join := func(items ...[]byte) []byte { return bytes.Join(items, nil) }
	for _, test := range []struct {
		name  string
		reply []byte
	}{
		{"NAK", xmlResponse(`value="NAK"`)},
		{"authorization", xmlLog("Authentication required")},
		{"signed-validation", xmlLog("Validation is enabled.")},
		{"rawmode", join(header, data, xmlResponse(`value="ACK" rawmode="true"`))},
		{"rawmode-before-data", xmlResponse(`value="ACK" rawmode="true"`)},
		{"no-header", join(data, ack)},
		{"wrong-address", join(xmlLog("Using address 0x80000000"), data, ack)},
		{"duplicate-header", join(header, header, data, ack)},
		{"short-data", join(header, xmlLog("0x01 0x02 0x03"), ack)},
		{"extra-data", join(header, xmlLog("0x01 0x02 0x03 0x04 0x05"), ack)},
		{"bad-hex", join(header, xmlLog("0x01 0x02 0x03 0xGG"), ack)},
		{"short-token", join(header, xmlLog("0x01 0x02 0x03 0x4"), ack)},
		{"early-ack", join(header, ack)},
		{"missing-ack", join(header, data)},
		{"extra-ack", join(header, data, ack, ack)},
		{"trailing-log", join(header, data, ack, xmlLog("0x05"))},
		{"partial-trailing-xml", join(header, data, ack, []byte("<data>"))},
		{"duplicate-attribute", []byte(`<data><log value="a" value="b"/></data>`)},
		{"namespace", []byte(`<data xmlns="other"><log value="a"/></data>`)},
		{"inner-text", []byte(`<data>unexpected<log value="a"/></data>`)},
		{"malformed-xml", []byte(`<data><log value="bad></data>`)},
		{"empty-document-flood", bytes.Repeat([]byte("<data></data>"), 100)},
		{"log-flood", bytes.Repeat(header, 100)},
		{"oversized-log", xmlLog(strings.Repeat("x", pixi7PeekMaxXML))},
		{"response-attribute", join(header, data, xmlResponse(`value="ACK" authorize="1"`))},
	} {
		t.Run(test.name, func(t *testing.T) {
			wire := &transcriptTransport{steps: []transcriptStep{{pixi7PeekXML(r), test.reply}}}
			f := NewFirehose(wire, FirehoseOptions{Timeout: 50 * time.Millisecond})
			if got, err := f.readPixi7Range(context.Background(), p, "prb.bin"); err == nil || got != nil {
				t.Fatalf("accepted bad response: bytes=%x err=%v", got, err)
			}
			if wire.step != 1 {
				t.Fatalf("unexpected request count %d", wire.step)
			}
		})
	}
}

type pixi7QuietTransport struct{ writes int }

func (t *pixi7QuietTransport) Read(ctx context.Context, _ []byte) (int, error) {
	<-ctx.Done()
	return 0, ctx.Err()
}
func (t *pixi7QuietTransport) Write(ctx context.Context, b []byte) (int, error) {
	if err := ctx.Err(); err != nil {
		return 0, err
	}
	t.writes++
	return len(b), nil
}
func (*pixi7QuietTransport) Close() error { return nil }

func TestPixi7PeekTimeoutCancellationAndUnconfiguredSession(t *testing.T) {
	p, _ := pixi7TestProfile(t)
	for _, canceled := range []bool{false, true} {
		t.Run(fmt.Sprint(canceled), func(t *testing.T) {
			wire := &pixi7QuietTransport{}
			f := NewFirehose(wire, FirehoseOptions{Timeout: 20 * time.Millisecond})
			ctx, cancel := context.WithCancel(context.Background())
			defer cancel()
			if canceled {
				time.AfterFunc(2*time.Millisecond, cancel)
			}
			_, err := f.readPixi7Range(ctx, p, "prb.bin")
			want := context.DeadlineExceeded
			if canceled {
				want = context.Canceled
			}
			if !errors.Is(err, want) || wire.writes != 1 {
				t.Fatalf("err=%v writes=%d", err, wire.writes)
			}
		})
	}
	wire := &pixi7QuietTransport{}
	f := NewFirehose(wire, FirehoseOptions{})
	if err := f.ReadPixi7Printk(context.Background(), func(string, []byte) error { return nil }); err == nil || wire.writes != 0 {
		t.Fatal("unconfigured diagnostics started")
	}
	f.configured = true
	if err := f.ReadPixi7Printk(context.Background(), nil); err == nil || wire.writes != 0 {
		t.Fatal("missing output callback started diagnostics")
	}
	if _, err := f.readPixi7Range(context.Background(), p, "arbitrary.bin"); err == nil || wire.writes != 0 {
		t.Fatal("unknown range started diagnostics")
	}
	ctx, cancel := context.WithCancel(context.Background())
	cancel()
	if err := f.ReadPixi7Printk(ctx, func(string, []byte) error { return nil }); !errors.Is(err, context.Canceled) || wire.writes != 0 {
		t.Fatal("canceled capture started diagnostics")
	}
}

func pixi7ProgressFields(t *testing.T, err error) map[string]string {
	t.Helper()
	if err == nil {
		t.Fatal("missing diagnostic failure")
	}
	const marker = "[diagnostic progress: "
	message := err.Error()
	if strings.Count(message, marker) != 1 {
		t.Fatalf("missing or repeated progress record: %s", message)
	}
	start := strings.Index(message, marker) + len(marker)
	if !strings.HasSuffix(message, "]") {
		t.Fatalf("invalid progress record: %s", message)
	}
	fields := map[string]string{}
	for _, token := range strings.Fields(message[start : len(message)-1]) {
		parts := strings.SplitN(token, "=", 2)
		if len(parts) != 2 {
			t.Fatalf("invalid progress field %q", token)
		}
		if _, exists := fields[parts[0]]; exists {
			t.Fatalf("duplicate progress field %s", parts[0])
		}
		fields[parts[0]] = parts[1]
	}
	return fields
}

type pixi7CancelAfterReply struct {
	*transcriptTransport
	cancel context.CancelFunc
}

func (t *pixi7CancelAfterReply) Read(ctx context.Context, data []byte) (int, error) {
	if len(t.pending) == 0 {
		t.cancel()
		return 0, ctx.Err()
	}
	return t.transcriptTransport.Read(ctx, data)
}

func TestPixi7FailureProgressDistinguishesIncompleteResponses(t *testing.T) {
	p, content := pixi7TestProfile(t)
	r, _ := p.namedRange("fingerprint.bin")
	header := xmlLog(fmt.Sprintf("Using address 0x%x", r.Address))
	ack := xmlResponse(`value="ACK"`)
	complete := pixi7PeekReply(r, content[r.Filename])
	withoutACK := bytes.TrimSuffix(complete, ack)
	firstBatch := bytes.TrimSuffix(pixi7PeekReply(r, content[r.Filename][:pixi7PeekBatch]), ack)
	partialXML := []byte(`<data><log value="0x53`)
	largePartialXML := append([]byte(`<data><log value="`), bytes.Repeat([]byte{0x1b, '\n', '\r', 0xff}, 100)...)
	join := func(items ...[]byte) []byte { return bytes.Join(items, nil) }
	for _, test := range []struct {
		name                       string
		reply, pending             []byte
		echo, cancel               bool
		decoded, documents, framed int
	}{
		{"no-response", nil, nil, false, false, 0, 0, 0},
		{"echo-only", header, nil, true, false, 0, 1, len(header)},
		{"one-valid-data-batch", firstBatch, nil, true, false, 51, 2, len(firstBatch)},
		{"complete-data-without-ACK", withoutACK, nil, true, false, r.Size, 11, len(withoutACK)},
		{"partial-XML-after-echo", join(header, partialXML), partialXML, true, false, 0, 1, len(header)},
		{"bounded-hex-for-binary-pending", largePartialXML, largePartialXML, false, false, 0, 0, 0},
		{"canceled-after-valid-data", firstBatch, nil, true, true, 51, 2, len(firstBatch)},
	} {
		t.Run(test.name, func(t *testing.T) {
			wire := &transcriptTransport{readLimit: 13, steps: []transcriptStep{{pixi7PeekXML(r), test.reply}}}
			ctx, cancel := context.WithCancel(context.Background())
			defer cancel()
			var transport Transport = wire
			if test.cancel {
				transport = &pixi7CancelAfterReply{wire, cancel}
			}
			f := NewFirehose(transport, FirehoseOptions{})
			// Configure and previous requests must not inflate this request's
			// reported wire or framed-document counts.
			f.w.readBytes = 123456
			f.documents = 37
			saved := 0
			err := f.readPixi7Printk(ctx, p, func(string, []byte) error { saved++; return nil })
			wantErr := context.DeadlineExceeded
			if test.cancel {
				wantErr = context.Canceled
			}
			if !errors.Is(err, wantErr) || saved != 0 || wire.step != 1 || !bytes.Equal(wire.written, pixi7PeekXML(r)) {
				t.Fatalf("err=%v saved=%d requests=%d", err, saved, wire.step)
			}
			fields := pixi7ProgressFields(t, err)
			prefix := test.pending
			if len(prefix) > 64 {
				prefix = prefix[:64]
			}
			want := map[string]string{
				"address_echo_accepted": strconv.FormatBool(test.echo), "ack_accepted": "false",
				"decoded_bytes": strconv.Itoa(test.decoded), "requested_bytes": strconv.Itoa(r.Size),
				"xml_documents": strconv.Itoa(test.documents), "xml_bytes": strconv.Itoa(test.framed),
				"wire_bytes": strconv.Itoa(len(test.reply)), "pending_bytes": strconv.Itoa(len(test.pending)),
				"initial_pending_bytes": "0", "pending_prefix_hex": hex.EncodeToString(prefix),
			}
			if len(fields) != len(want) {
				t.Fatalf("unexpected progress fields: %v", fields)
			}
			for name, value := range want {
				if fields[name] != value {
					t.Fatalf("%s=%q, want %q; error: %v", name, fields[name], value, err)
				}
			}
			if len(fields["pending_prefix_hex"]) > 128 || len(err.Error()) > 1024 ||
				strings.ContainsAny(err.Error(), "\x1b\r\n") {
				t.Fatalf("diagnostic failure text is unbounded or unsafe: %q", err)
			}
		})
	}
}

func TestPixi7FailureProgressIncludesRejectedTrailingDocument(t *testing.T) {
	p, _ := pixi7TestProfile(t)
	r, _ := p.namedRange("prb.bin")
	reply := append(pixi7PeekReply(r, []byte{1, 2, 3, 4}), xmlResponse(`value="ACK"`)...)
	wire := &transcriptTransport{steps: []transcriptStep{{pixi7PeekXML(r), reply}}}
	f := NewFirehose(wire, FirehoseOptions{})
	data, err := f.readPixi7Range(context.Background(), p, "prb.bin")
	if err == nil || data != nil || wire.step != 1 || !strings.Contains(err.Error(), "extra diagnostic response after ACK") {
		t.Fatalf("bytes=%x err=%v requests=%d", data, err, wire.step)
	}
	fields := pixi7ProgressFields(t, err)
	for name, want := range map[string]string{
		"address_echo_accepted": "true", "ack_accepted": "true", "decoded_bytes": "4",
		"requested_bytes": "4", "xml_documents": "4", "xml_bytes": strconv.Itoa(len(reply)),
		"wire_bytes": strconv.Itoa(len(reply)), "pending_bytes": "0", "pending_prefix_hex": "",
		"initial_pending_bytes": "0",
	} {
		if fields[name] != want {
			t.Fatalf("%s=%q, want %q", name, fields[name], want)
		}
	}
}

func TestPixi7FailureProgressSeparatesPrebufferedInput(t *testing.T) {
	p, _ := pixi7TestProfile(t)
	r, _ := p.namedRange("prb.bin")
	header := xmlLog(fmt.Sprintf("Using address 0x%x", r.Address))
	reply := xmlLog("0x01 0x02 0x03 0x04 ")
	wire := &transcriptTransport{steps: []transcriptStep{{pixi7PeekXML(r), reply}}}
	f := NewFirehose(wire, FirehoseOptions{})
	f.w.pending = append([]byte(nil), header...)
	f.w.readBytes = 123456
	data, err := f.readPixi7Range(context.Background(), p, "prb.bin")
	if !errors.Is(err, context.DeadlineExceeded) || data != nil || wire.step != 1 {
		t.Fatalf("bytes=%x err=%v requests=%d", data, err, wire.step)
	}
	fields := pixi7ProgressFields(t, err)
	for name, want := range map[string]string{
		"address_echo_accepted": "true", "ack_accepted": "false", "decoded_bytes": "4",
		"requested_bytes": "4", "xml_documents": "2", "xml_bytes": strconv.Itoa(len(header) + len(reply)),
		"wire_bytes": strconv.Itoa(len(reply)), "initial_pending_bytes": strconv.Itoa(len(header)),
		"pending_bytes": "0", "pending_prefix_hex": "",
	} {
		if fields[name] != want {
			t.Fatalf("%s=%q, want %q", name, fields[name], want)
		}
	}
}
