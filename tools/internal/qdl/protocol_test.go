// SPDX-License-Identifier: BSD-3-Clause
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
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"
)

type transcriptStep struct{ want, reply []byte }
type transcriptTransport struct {
	pending               []byte
	steps                 []transcriptStep
	step, offset          int
	readLimit, writeLimit int
	written               []byte
}

func (s *transcriptTransport) Read(ctx context.Context, b []byte) (int, error) {
	if err := ctx.Err(); err != nil {
		return 0, err
	}
	if len(s.pending) == 0 {
		return 0, context.DeadlineExceeded
	}
	n := len(b)
	if n > len(s.pending) {
		n = len(s.pending)
	}
	if s.readLimit > 0 && n > s.readLimit {
		n = s.readLimit
	}
	copy(b, s.pending[:n])
	s.pending = s.pending[n:]
	return n, nil
}
func (s *transcriptTransport) Write(ctx context.Context, b []byte) (int, error) {
	if err := ctx.Err(); err != nil {
		return 0, err
	}
	if s.step >= len(s.steps) {
		return 0, fmt.Errorf("unexpected write %x", b)
	}
	n := len(b)
	if s.writeLimit > 0 && n > s.writeLimit {
		n = s.writeLimit
	}
	expect := s.steps[s.step].want[s.offset:]
	if n > len(expect) || !bytes.Equal(b[:n], expect[:n]) {
		return 0, fmt.Errorf("step %d offset %d: want %q, got %q", s.step, s.offset, expect, b[:n])
	}
	s.written = append(s.written, b[:n]...)
	s.offset += n
	if s.offset == len(s.steps[s.step].want) {
		s.pending = append(s.pending, s.steps[s.step].reply...)
		s.step++
		s.offset = 0
	}
	return n, nil
}
func (s *transcriptTransport) Close() error { return nil }
func (s *transcriptTransport) done(t *testing.T) {
	t.Helper()
	if s.step != len(s.steps) || s.offset != 0 {
		t.Fatalf("transcript stopped at step %d/%d", s.step, len(s.steps))
	}
}

func xmlResponse(attrs string) []byte {
	return []byte(`<?xml version="1.0"?><data><response ` + attrs + `/></data>`)
}
func xmlLog(message string) []byte {
	return []byte(`<?xml version="1.0"?><data><log value="` + message + `"/></data>`)
}
func configureXML(size int) []byte {
	return []byte(fmt.Sprintf("<?xml version=\"1.0\" encoding=\"UTF-8\"?>\n<data><configure MaxPayloadSizeToTargetInBytes=\"%d\" MemoryName=\"emmc\" SkipStorageInit=\"0\" Verbose=\"0\" ZlpAwareHost=\"1\"/></data>\n", size))
}
func programXML(start string, sectors int) []byte {
	return []byte(fmt.Sprintf("<?xml version=\"1.0\" encoding=\"UTF-8\"?>\n<data><program SECTOR_SIZE_IN_BYTES=\"512\" num_partition_sectors=\"%d\" physical_partition_number=\"0\" start_sector=\"%s\"/></data>\n", sectors, start))
}
func saharaHelloPacket() []byte { return saharaPacket(1, 2, 1, 48, 0, 0, 0, 0, 0, 0, 0) }
func saharaHelloReply() []byte  { return saharaPacket(2, 2, 1, 0, 0, 0, 0, 0, 0, 0, 0) }
func writeTestFile(t *testing.T, name string, data []byte) string {
	t.Helper()
	path := filepath.Join(t.TempDir(), name)
	if err := os.WriteFile(path, data, 0600); err != nil {
		t.Fatal(err)
	}
	return path
}

func TestSaharaFragmentedShortWritesAndFirehoseHandoff(t *testing.T) {
	programmer := []byte("ELF programmer data")
	path := writeTestFile(t, "programmer.mbn", programmer)
	read64 := make([]byte, 32)
	binary.LittleEndian.PutUint32(read64, 0x12)
	binary.LittleEndian.PutUint32(read64[4:], 32)
	binary.LittleEndian.PutUint64(read64[8:], 13)
	binary.LittleEndian.PutUint64(read64[16:], 4)
	binary.LittleEndian.PutUint64(read64[24:], uint64(len(programmer)-4))
	doneWithBanner := append(saharaPacket(6, 1), xmlLog("Firehose ready")...)
	s := &transcriptTransport{pending: saharaHelloPacket(), readLimit: 3, writeLimit: 5, steps: []transcriptStep{
		{saharaHelloReply(), saharaPacket(3, 13, 0, 4)},
		{programmer[:4], read64},
		{programmer[4:], saharaPacket(4, 13, 0)},
		{saharaPacket(5), doneWithBanner},
		{configureXML(1048576), xmlResponse(`value="ACK" MaxPayloadSizeToTargetInBytes="1048576"`)},
	}}
	if err := UploadProgrammer(context.Background(), s, path, SaharaOptions{}); err != nil {
		t.Fatal(err)
	}
	if !bytes.Contains(s.pending, []byte("Firehose ready")) {
		t.Fatal("Sahara consumed the Firehose banner")
	}
	if err := NewFirehose(s, FirehoseOptions{}).Configure(context.Background()); err != nil {
		t.Fatal(err)
	}
	s.done(t)
}

func TestSaharaRejectsUnsafeAndUnsupportedRequests(t *testing.T) {
	path := writeTestFile(t, "loader.mbn", []byte("12345678"))
	for _, tc := range []struct {
		name    string
		request []byte
		want    string
	}{
		{"range", saharaPacket(3, 13, 7, 2), "range"},
		{"wrong-image", saharaPacket(3, 42, 0, 4), "image 42"},
		{"authentication", saharaPacket(4, 13, 0x21), "authentication"},
		{"wrong-length", saharaPacket(3, 13, 0), "length"},
	} {
		t.Run(tc.name, func(t *testing.T) {
			s := &transcriptTransport{pending: saharaHelloPacket(), steps: []transcriptStep{{saharaHelloReply(), tc.request}}}
			err := UploadProgrammer(context.Background(), s, path, SaharaOptions{})
			if err == nil || !strings.Contains(err.Error(), tc.want) {
				t.Fatalf("wanted %q, got %v", tc.want, err)
			}
			s.done(t)
		})
	}
}

func TestSaharaDonePendingRequiresExplicitQuirk(t *testing.T) {
	path := writeTestFile(t, "loader.mbn", []byte("x"))
	for _, allow := range []bool{false, true} {
		s := &transcriptTransport{pending: saharaHelloPacket(), steps: []transcriptStep{{saharaHelloReply(), saharaPacket(3, 13, 0, 1)}, {[]byte("x"), saharaPacket(4, 13, 0)}, {saharaPacket(5), saharaPacket(6, 0)}}}
		err := UploadProgrammer(context.Background(), s, path, SaharaOptions{AllowDonePending: allow})
		if (err == nil) != allow {
			t.Fatalf("allow=%t err=%v", allow, err)
		}
	}
}

func TestSaharaEarlyEndImageReportsStatus(t *testing.T) {
	path := writeTestFile(t, "loader.mbn", []byte("programmer"))
	for _, tc := range []struct {
		status uint32
		want   string
	}{
		{0, "status=0x00 (success) in invalid state"},
		{1, "status=0x01 (invalid command in current state)"},
		{5, "status=0x05 (invalid packet size)"},
		{0x21, "status=0x21 (hash table authentication failed)"},
		{0x1234, "status=0x1234 (unknown Sahara status)"},
	} {
		t.Run(fmt.Sprintf("status-%x", tc.status), func(t *testing.T) {
			s := &transcriptTransport{pending: saharaPacket(saharaEndImage, 0, tc.status), readLimit: 3}
			err := UploadProgrammer(context.Background(), s, path, SaharaOptions{})
			if err == nil || !strings.Contains(err.Error(), "END_OF_IMAGE image=0") || !strings.Contains(err.Error(), tc.want) {
				t.Fatalf("lost status before HELLO: %v", err)
			}
			if len(s.written) != 0 {
				t.Fatal("sent bytes after unsolicited END_OF_IMAGE")
			}
		})
	}
}

func TestSaharaReceiveTimeoutNamesStage(t *testing.T) {
	path := writeTestFile(t, "loader.mbn", []byte("x"))
	for _, tc := range []struct {
		stage   string
		pending []byte
		steps   []transcriptStep
	}{
		{stage: "before HELLO"},
		{stage: "during image transfer", pending: saharaHelloPacket(), steps: []transcriptStep{{saharaHelloReply(), nil}}},
		{stage: "waiting for DONE_RESPONSE", pending: saharaHelloPacket(), steps: []transcriptStep{
			{saharaHelloReply(), saharaPacket(saharaRead32, 13, 0, 1)},
			{[]byte("x"), saharaPacket(saharaEndImage, 13, 0)},
			{saharaPacket(saharaDone), nil},
		}},
	} {
		t.Run(tc.stage, func(t *testing.T) {
			s := &transcriptTransport{pending: tc.pending, steps: tc.steps}
			err := UploadProgrammer(context.Background(), s, path, SaharaOptions{})
			if !errors.Is(err, context.DeadlineExceeded) || !strings.Contains(err.Error(), tc.stage) {
				t.Fatalf("lost timeout stage %q: %v", tc.stage, err)
			}
			s.done(t)
		})
	}
}

func TestFirehoseNegotiateProgramPaddingPatchReset(t *testing.T) {
	dir := t.TempDir()
	image := bytes.Repeat([]byte{0xa5}, 513)
	if err := os.WriteFile(filepath.Join(dir, "boot.img"), image, 0600); err != nil {
		t.Fatal(err)
	}
	xmlPath := filepath.Join(dir, "rawprogram0.xml")
	descriptor := `<data><program SECTOR_SIZE_IN_BYTES="512" physical_partition_number="0" start_sector="40" num_partition_sectors="16" filename="boot.img"/><patch SECTOR_SIZE_IN_BYTES="512" physical_partition_number="0" start_sector="1" byte_offset="16" size_in_bytes="4" filename="DISK" value="CRC32(1,92)"/></data>`
	if err := os.WriteFile(xmlPath, []byte(descriptor), 0600); err != nil {
		t.Fatal(err)
	}
	plan, err := LoadPlan([]string{xmlPath}, nil)
	if err != nil {
		t.Fatal(err)
	}
	padding := make([]byte, 1024)
	copy(padding, image)
	s := &transcriptTransport{readLimit: 11, writeLimit: 17, steps: []transcriptStep{
		{configureXML(1048576), xmlResponse(`value="NAK" MaxPayloadSizeToTargetInBytes="8192"`)},
		{configureXML(8192), append(xmlResponse(`value="ACK" MaxPayloadSizeToTargetInBytes="8192"`), xmlLog("configured")...)},
		{programXML("40", 2), xmlResponse(`value="ACK" rawmode="true"`)},
		{padding, xmlResponse(`value="ACK" rawmode="false"`)},
		{[]byte("<?xml version=\"1.0\" encoding=\"UTF-8\"?>\n<data><patch SECTOR_SIZE_IN_BYTES=\"512\" byte_offset=\"16\" filename=\"DISK\" physical_partition_number=\"0\" size_in_bytes=\"4\" start_sector=\"1\" value=\"CRC32(1,92)\"/></data>\n"), xmlResponse(`value="ACK"`)},
		{[]byte("<?xml version=\"1.0\" encoding=\"UTF-8\"?>\n<data><power value=\"reset\"/></data>\n"), xmlResponse(`value="ACK"`)},
	}}
	f := NewFirehose(s, FirehoseOptions{})
	if err := f.Configure(context.Background()); err != nil {
		t.Fatal(err)
	}
	if f.payload != 8192 {
		t.Fatalf("payload %d", f.payload)
	}
	if err := f.Execute(context.Background(), plan); err != nil {
		t.Fatal(err)
	}
	if err := f.Reset(context.Background()); err != nil {
		t.Fatal(err)
	}
	s.done(t)
}

func TestFirehoseBoundedProgramUsesContiguousOffsetsAndFinalACKs(t *testing.T) {
	image := make([]byte, 5*512+9)
	for i := range image {
		image[i] = byte(i/512 + 1)
	}
	path := writeTestFile(t, "apps.img", image)
	file, err := os.Open(path)
	if err != nil {
		t.Fatal(err)
	}
	defer file.Close()
	op := Operation{Kind: "program", Label: "system", Filename: path, StartSector: "40",
		NumSectors: 5, SectorSize: 512, FileOffset: 512, DataBytes: uint64(len(image) - 512)}
	ready := xmlResponse(`value="ACK" rawmode="true"`)
	ack := xmlResponse(`value="ACK" rawmode="false"`)
	tail := make([]byte, 512)
	copy(tail, image[5*512:])
	for _, fail := range []bool{false, true} {
		s := &transcriptTransport{writeLimit: 147, steps: []transcriptStep{
			{programXML("40", 2), ready}, {image[512:1536], ack},
			{programXML("42", 2), ready}, {image[1536:2560], ack},
			{programXML("44", 1), ready}, {tail, ack},
		}}
		if fail {
			s.steps = s.steps[:4]
			s.steps[3].reply = xmlResponse(`value="NAK" rawmode="false"`)
		}
		var progress []uint64
		f := NewFirehose(s, FirehoseOptions{MaxProgramSectors: 2, Progress: func(label string, done, total uint64) {
			if label != "system" || total != 2560 || len(s.pending) != 0 {
				t.Fatal("range reported before ACK or progress reset")
			}
			progress = append(progress, done)
		}})
		f.payload = 8192
		err := f.program(context.Background(), op, file)
		if fail {
			if err == nil || !strings.Contains(err.Error(), "NAK") || fmt.Sprint(progress) != "[1024]" {
				t.Fatalf("advanced past failed ACK: %v %v", err, progress)
			}
		} else if err != nil || fmt.Sprint(progress) != "[1024 2048 2560]" {
			t.Fatalf("program: %v %v", err, progress)
		}
		s.done(t)
	}
}

type stalledProgramTransport struct {
	*transcriptTransport
	calls     int
	remaining time.Duration
}

func (s *stalledProgramTransport) Write(ctx context.Context, data []byte) (int, error) {
	if s.step != 3 {
		return s.transcriptTransport.Write(ctx, data)
	}
	s.calls++
	deadline, _ := ctx.Deadline()
	s.remaining = time.Until(deadline)
	return 128, context.DeadlineExceeded
}

func TestFirehoseStalledProgramReportsPartialWriteAndNeverReplays(t *testing.T) {
	data := make([]byte, 1536)
	path := writeTestFile(t, "apps.img", data)
	file, err := os.Open(path)
	if err != nil {
		t.Fatal(err)
	}
	defer file.Close()
	ready := xmlResponse(`value="ACK" rawmode="true"`)
	for _, parent := range []time.Duration{5 * time.Second, 3 * time.Minute} {
		s := &stalledProgramTransport{transcriptTransport: &transcriptTransport{steps: []transcriptStep{
			{programXML("40", 1), ready}, {data[:512], xmlResponse(`value="ACK"`)},
			{programXML("41", 1), ready},
		}}}
		f := NewFirehose(s, FirehoseOptions{Timeout: time.Second, RawWriteTimeout: 2 * time.Minute, MaxProgramSectors: 1})
		f.payload = 512
		ctx, cancel := context.WithTimeout(context.Background(), parent)
		err := f.program(ctx, Operation{StartSector: "40", SectorSize: 512, NumSectors: 3, DataBytes: 1536}, file)
		cancel()
		want := min(parent, 2*time.Minute)
		if s.remaining > want || s.remaining < want-time.Second || s.calls != 1 ||
			!errors.Is(err, context.DeadlineExceeded) || !strings.Contains(err.Error(), "sector 41 (512 bytes previously acknowledged)") ||
			!strings.Contains(err.Error(), "640 of 1536 bytes") {
			t.Fatalf("deadline=%s calls=%d error=%v", s.remaining, s.calls, err)
		}
		s.done(t)
	}
}

func TestFirehoseReadPreservesCoalescedBinaryAndACK(t *testing.T) {
	data := bytes.Repeat([]byte{0x9a}, 512)
	copy(data, []byte("\x00\n\r\t <data>this is binary</data>"))
	reply := append(xmlResponse(`value="ACK" rawmode="true"`), data...)
	reply = append(reply, xmlResponse(`value="ACK" rawmode="false"`)...)
	s := &transcriptTransport{steps: []transcriptStep{
		{configureXML(1048576), xmlResponse(`value="ACK"`)},
		{[]byte("<?xml version=\"1.0\" encoding=\"UTF-8\"?>\n<data><read SECTOR_SIZE_IN_BYTES=\"512\" num_partition_sectors=\"1\" physical_partition_number=\"0\" start_sector=\"4\"/></data>\n"), reply},
	}}
	f := NewFirehose(s, FirehoseOptions{})
	if err := f.Configure(context.Background()); err != nil {
		t.Fatal(err)
	}
	var got bytes.Buffer
	if err := f.Read(context.Background(), 0, 4, 1, 512, &got); err != nil {
		t.Fatal(err)
	}
	if !bytes.Equal(data, got.Bytes()) {
		t.Fatalf("binary altered: got %x", got.Bytes()[:32])
	}
	s.done(t)
}

func TestDirectReadPreservesOpaqueBytesAndCoalescedFinalResponse(t *testing.T) {
	for _, prefix := range [][]byte{
		make([]byte, 440),
		[]byte("\x00\n\r\t  \x00"),
		xmlResponse(`value="ACK" rawmode="true"`),
	} {
		for _, fragment := range []int{0, 127, 513} {
			t.Run(fmt.Sprintf("prefix-%x/fragment-%d", prefix[:min(4, len(prefix))], fragment), func(t *testing.T) {
				data := make([]byte, 1024)
				copy(data, prefix)
				data[510], data[511] = 0x55, 0xaa
				copy(data[512:], []byte("EFI PART"))
				copy(data[700:], []byte("</data> arbitrary binary XML-like contents"))
				reply := append(append([]byte(nil), data...), xmlLog("Finished sector address 0")...)
				reply = append(reply, xmlResponse(`value="ACK" rawmode="false"`)...)
				s := &transcriptTransport{readLimit: fragment, steps: []transcriptStep{
					{configureXML(8192), xmlResponse(`value="ACK" MaxPayloadSizeFromTargetInBytes="4096"`)},
					{[]byte("<?xml version=\"1.0\" encoding=\"UTF-8\"?>\n<data><read SECTOR_SIZE_IN_BYTES=\"512\" num_partition_sectors=\"2\" physical_partition_number=\"0\" start_sector=\"0\"/></data>\n"), reply},
				}}
				completed := 0
				f := NewFirehose(s, FirehoseOptions{MaxPayloadSize: 8192, ReadMode: "direct",
					Progress: func(_ string, done, total uint64) {
						if done == total {
							completed++
						}
					}})
				if err := f.Configure(context.Background()); err != nil {
					t.Fatal(err)
				}
				var out bytes.Buffer
				if err := f.Read(context.Background(), 0, 0, 2, 512, &out); err != nil {
					t.Fatal(err)
				}
				if !bytes.Equal(out.Bytes(), data) || completed != 1 {
					t.Fatalf("raw data changed or completion missing: bytes=%d completed=%d", out.Len(), completed)
				}
				s.done(t)
			})
		}
	}
}

func TestDirectReadSpansTargetChunks(t *testing.T) {
	data := make([]byte, 3*4096)
	for i := range data {
		data[i] = byte(i * 17)
	}
	s := &framedReadTransport{frames: []framedResponse{
		{1, xmlResponse(`value="ACK" MaxPayloadSizeFromTargetInBytes="4096"`)},
		{2, data[:4096]},
		{2, data[4096:8192]},
		{2, append(append([]byte(nil), data[8192:]...), xmlResponse(`value="ACK"`)...)}},
	}
	f := NewFirehose(s, FirehoseOptions{ReadMode: "direct"})
	if err := f.Configure(context.Background()); err != nil {
		t.Fatal(err)
	}
	var out bytes.Buffer
	if err := f.Read(context.Background(), 0, 0, 24, 512, &out); err != nil {
		t.Fatal(err)
	}
	if !bytes.Equal(out.Bytes(), data) || s.writes != 2 || len(s.frames) != 0 {
		t.Fatal("short target chunks ended the read early or left bytes unconsumed")
	}
}

func TestReadRequiresFinalACKBeforeSuccessProgress(t *testing.T) {
	for _, mode := range []string{"standard", "direct"} {
		for _, tc := range []struct {
			name string
			data []byte
			tail []byte
		}{
			{"short-data", bytes.Repeat([]byte{0x91}, 100), nil},
			{"missing-ack", bytes.Repeat([]byte{0x91}, 512), nil},
			{"nak", bytes.Repeat([]byte{0x91}, 512), xmlResponse(`value="NAK" rawmode="false"`)},
			{"wrong-rawmode", bytes.Repeat([]byte{0x91}, 512), xmlResponse(`value="ACK" rawmode="true"`)},
			{"log-only", bytes.Repeat([]byte{0x91}, 512), xmlLog("Finished sector address 0")},
		} {
			t.Run(mode+"/"+tc.name, func(t *testing.T) {
				reply := append(append([]byte(nil), tc.data...), tc.tail...)
				if mode == "standard" {
					reply = append(xmlResponse(`value="ACK" rawmode="true"`), reply...)
				}
				s := &framedReadTransport{frames: []framedResponse{{1, xmlResponse(`value="ACK"`)}, {2, reply}}}
				completed := false
				f := NewFirehose(s, FirehoseOptions{ReadMode: mode, Progress: func(_ string, done, total uint64) {
					completed = completed || done == total
				}})
				if err := f.Configure(context.Background()); err != nil {
					t.Fatal(err)
				}
				var out bytes.Buffer
				if err := f.Read(context.Background(), 0, 0, 1, 512, &out); err == nil {
					t.Fatal("accepted incomplete/failed read")
				}
				if completed || !bytes.Equal(out.Bytes(), tc.data) || s.writes != 2 {
					t.Fatal("reported success, changed partial bytes, or repeated read")
				}
			})
		}
	}
}

func TestDirectReadRequiresCleanControlBoundary(t *testing.T) {
	partial := []byte(`<data><log value="unfinished`)
	s := &framedReadTransport{frames: []framedResponse{{1, append(xmlResponse(`value="ACK"`), partial...)}}}
	f := NewFirehose(s, FirehoseOptions{ReadMode: "direct"})
	if err := f.Configure(context.Background()); err != nil {
		t.Fatal(err)
	}
	var out bytes.Buffer
	err := f.Read(context.Background(), 0, 0, 1, 512, &out)
	if err == nil || !strings.Contains(err.Error(), "incomplete control response") || s.writes != 1 || out.Len() != 0 {
		t.Fatalf("issued direct read with pending control bytes: %v", err)
	}
	if !bytes.Equal(f.w.pending, partial) {
		t.Fatal("discarded incomplete control document")
	}
}

func TestFirehoseNAKIsNotSuccess(t *testing.T) {
	s := &transcriptTransport{steps: []transcriptStep{{configureXML(1048576), append(xmlLog("storage failed"), xmlResponse(`value="NAK"`)...)}}}
	err := NewFirehose(s, FirehoseOptions{}).Configure(context.Background())
	if err == nil || !strings.Contains(err.Error(), "NAK") {
		t.Fatalf("got %v", err)
	}
	s.done(t)
}

type noProgressTransport struct{}

func (noProgressTransport) Read(context.Context, []byte) (int, error)  { return 0, nil }
func (noProgressTransport) Write(context.Context, []byte) (int, error) { return 0, nil }
func (noProgressTransport) Close() error                               { return nil }

func TestNoProgressAndCancellation(t *testing.T) {
	w := wire{t: noProgressTransport{}}
	if err := w.write(context.Background(), []byte("x")); !errors.Is(err, io.ErrNoProgress) {
		t.Fatalf("got %v", err)
	}
	if err := w.readMore(context.Background()); !errors.Is(err, io.ErrNoProgress) {
		t.Fatalf("got %v", err)
	}
	ctx, cancel := context.WithCancel(context.Background())
	cancel()
	s := &transcriptTransport{}
	if err := NewFirehose(s, FirehoseOptions{}).Configure(ctx); !errors.Is(err, context.Canceled) {
		t.Fatalf("got %v", err)
	}
	if len(s.written) != 0 {
		t.Fatal("wrote after cancellation")
	}
}

type logFloodTransport struct{}

func (logFloodTransport) Read(ctx context.Context, b []byte) (int, error) {
	if err := ctx.Err(); err != nil {
		return 0, err
	}
	return copy(b, xmlLog("still busy")), nil
}
func (logFloodTransport) Write(context.Context, []byte) (int, error) { return 0, nil }
func (logFloodTransport) Close() error                               { return nil }

func TestResponseDeadlineBoundsLogFlood(t *testing.T) {
	f := NewFirehose(logFloodTransport{}, FirehoseOptions{Timeout: time.Millisecond})
	start := time.Now()
	_, err := f.receive(context.Background())
	if !errors.Is(err, context.DeadlineExceeded) {
		t.Fatalf("got %v", err)
	}
	if time.Since(start) > time.Second {
		t.Fatal("response deadline reset by log traffic")
	}
}

type framedResponse struct {
	afterWrite int
	data       []byte
}
type framedReadTransport struct {
	writes int
	frames []framedResponse
	ended  bool
}

func (s *framedReadTransport) Read(ctx context.Context, b []byte) (int, error) {
	if err := ctx.Err(); err != nil {
		return 0, err
	}
	if len(s.frames) == 0 || s.writes < s.frames[0].afterWrite {
		return 0, context.DeadlineExceeded
	}
	n := copy(b, s.frames[0].data)
	s.frames[0].data = s.frames[0].data[n:]
	s.ended = len(s.frames[0].data) == 0
	if s.ended {
		s.frames = s.frames[1:]
	}
	return n, nil
}
func (s *framedReadTransport) Write(_ context.Context, b []byte) (int, error) {
	s.writes++
	return len(b), nil
}
func (s *framedReadTransport) Close() error                { return nil }
func (s *framedReadTransport) LastReadEndedTransfer() bool { return s.ended }

func TestReadStripsOnlyFramedXMLTrailerPreservingRawWhitespace(t *testing.T) {
	for _, trailer := range []string{"\n", "\r\n", "\x00\x00", ""} {
		t.Run(fmt.Sprintf("%x", trailer), func(t *testing.T) {
			data := make([]byte, 512)
			copy(data, []byte("\n\r\x00\t "))
			s := &framedReadTransport{frames: []framedResponse{
				{1, xmlResponse(`value="ACK"`)},
				{2, append(xmlResponse(`value="ACK" rawmode="true"`), []byte(trailer)...)},
				{2, data},
				{2, xmlResponse(`value="ACK" rawmode="false"`)},
			}}
			f := NewFirehose(s, FirehoseOptions{})
			if err := f.Configure(context.Background()); err != nil {
				t.Fatal(err)
			}
			var got bytes.Buffer
			if err := f.Read(context.Background(), 0, 0, 1, 512, &got); err != nil {
				t.Fatal(err)
			}
			if !bytes.Equal(data, got.Bytes()) {
				t.Fatalf("raw whitespace altered: got %x", got.Bytes())
			}
			if len(s.frames) != 0 {
				t.Fatal("unconsumed protocol frames")
			}
		})
	}
}

type startupBlockedTransport struct {
	transcriptTransport
}

func (s *startupBlockedTransport) Write(ctx context.Context, b []byte) (int, error) {
	if len(s.pending) != 0 {
		return 0, errors.New("legacy target blocks OUT until startup logs are drained")
	}
	return s.transcriptTransport.Write(ctx, b)
}

func TestConfigureDrainsStartupAndRetriesIgnoredProbe(t *testing.T) {
	ack := xmlResponse(`value="ACK" MaxPayloadSizeToTargetInBytes="8192"`)
	s := &startupBlockedTransport{transcriptTransport: transcriptTransport{
		pending: xmlLog("L8916 programmer startup"),
		steps: []transcriptStep{
			{configureXML(8192), nil}, // Programmer not yet listening.
			{configureXML(8192), append(append([]byte(nil), ack...), ack...)},
		},
	}}
	var logs []string
	f := NewFirehose(s, FirehoseOptions{MaxPayloadSize: 8192, Timeout: time.Second,
		Logf: func(format string, args ...any) { logs = append(logs, fmt.Sprintf(format, args...)) }})
	if err := f.Configure(context.Background()); err != nil {
		t.Fatal(err)
	}
	s.done(t)
	if !f.configured || f.payload != 8192 || len(s.pending) != 0 {
		t.Fatalf("configuration failed to settle: configured=%t payload=%d pending=%x", f.configured, f.payload, s.pending)
	}
	trace := strings.Join(logs, "\n")
	for _, expected := range []string{"Firehose TX", "Firehose RX", "L8916 programmer startup", "retrying"} {
		if !strings.Contains(trace, expected) {
			t.Errorf("debug trace lacks %q", expected)
		}
	}
}

func TestConfigureRejectsSignedValidationAndSaharaBeforeWrites(t *testing.T) {
	for _, tc := range []struct {
		name, message string
		data          []byte
	}{
		{"VIP", "signed Firehose validation", xmlLog("INFO: VIP is enabled, receiving the signed table of size 8192")},
		{"old-validation", "signed Firehose validation", xmlLog("Validation is enabled.")},
		{"sahara", "returned Sahara", saharaHelloPacket()},
		{"raw-mode", "raw-transfer mode", xmlResponse(`value="ACK" rawmode="true"`)},
	} {
		t.Run(tc.name, func(t *testing.T) {
			s := &transcriptTransport{pending: tc.data}
			err := NewFirehose(s, FirehoseOptions{}).Configure(context.Background())
			if err == nil || !strings.Contains(err.Error(), tc.message) {
				t.Fatalf("wanted %q, got %v", tc.message, err)
			}
			if len(s.written) != 0 {
				t.Fatal("sent configure despite incompatible startup state")
			}
		})
	}
}

func TestConfigureReportsSaharaEndImage(t *testing.T) {
	for _, beforeConfigure := range []bool{true, false} {
		for _, readLimit := range []int{0, 3, 1} {
			for _, tc := range []struct {
				status uint32
				want   string
			}{
				{0, "status=0x00 (success)"},
				{1, "status=0x01 (invalid command in current state)"},
				{5, "status=0x05 (invalid packet size)"},
				{0x21, "status=0x21 (hash table authentication failed)"},
			} {
				t.Run(fmt.Sprintf("startup-%t/read-%d/status-%x", beforeConfigure, readLimit, tc.status), func(t *testing.T) {
					packet := saharaPacket(saharaEndImage, 13, tc.status)
					s := &transcriptTransport{readLimit: readLimit}
					if beforeConfigure {
						s.pending = packet
					} else {
						s.steps = []transcriptStep{{configureXML(8192), packet}}
					}
					var logs []string
					f := NewFirehose(s, FirehoseOptions{MaxPayloadSize: 8192,
						Logf: func(format string, args ...any) { logs = append(logs, fmt.Sprintf(format, args...)) }})
					err := f.Configure(context.Background())
					if err == nil || !strings.Contains(err.Error(), "END_OF_IMAGE image=13") || !strings.Contains(err.Error(), tc.want) {
						t.Fatalf("missing Sahara status: %v", err)
					}
					if f.configured || (beforeConfigure && len(s.written) != 0) {
						t.Fatal("accepted or wrote into an unsolicited Sahara session")
					}
					if !strings.Contains(strings.Join(logs, "\n"), fmt.Sprintf("packet-prefix=%x", packet)) {
						t.Fatal("debug trace omitted complete END_OF_IMAGE bytes")
					}
					s.done(t)
				})
			}
		}
	}
}

func TestConfigureTruncatedSaharaIsNotSilence(t *testing.T) {
	packet := saharaPacket(saharaEndImage, 13, 5)
	for _, beforeConfigure := range []bool{true, false} {
		for _, size := range []int{8, 12, 15} {
			t.Run(fmt.Sprintf("startup-%t/bytes-%d", beforeConfigure, size), func(t *testing.T) {
				s := &transcriptTransport{readLimit: 3}
				if beforeConfigure {
					s.pending = packet[:size]
				} else {
					s.steps = []transcriptStep{{configureXML(8192), packet[:size]}}
				}
				f := NewFirehose(s, FirehoseOptions{MaxPayloadSize: 8192})
				err := f.Configure(context.Background())
				if err == nil || !strings.Contains(err.Error(), "incomplete packet") ||
					!strings.Contains(err.Error(), fmt.Sprintf("received %d of 16 bytes", size)) || errors.Is(err, context.DeadlineExceeded) {
					t.Fatalf("partial Sahara was hidden as silence: %v", err)
				}
				if f.configured || (beforeConfigure && len(s.written) != 0) {
					t.Fatal("sent configure despite recognized Sahara header")
				}
				s.done(t)
			})
		}
	}
}

type silentTransport struct{ written []byte }

func (s *silentTransport) Read(context.Context, []byte) (int, error) {
	return 0, context.DeadlineExceeded
}
func (s *silentTransport) Write(_ context.Context, b []byte) (int, error) {
	s.written = append(s.written, b...)
	return len(b), nil
}
func (s *silentTransport) Close() error { return nil }

func TestSilentConfigureHasBoundedDiagnostic(t *testing.T) {
	s := &silentTransport{}
	f := NewFirehose(s, FirehoseOptions{Timeout: 10 * time.Millisecond})
	start := time.Now()
	err := f.Configure(context.Background())
	if !errors.Is(err, context.DeadlineExceeded) || !strings.Contains(err.Error(), "no bytes received") ||
		!strings.Contains(err.Error(), "Sahara completion alone does not confirm") {
		t.Fatalf("missing useful timeout diagnostic: %v", err)
	}
	if time.Since(start) > time.Second || f.configured {
		t.Fatal("silent programmer was accepted or handoff deadline was not bounded")
	}
}

func TestCommandSelfClosingMatchesLegacyEnvelopeAndEscapesAttributes(t *testing.T) {
	s := &silentTransport{}
	f := NewFirehose(s, FirehoseOptions{})
	value := "<&\"'>"
	if err := f.send(context.Background(), "patch", map[string]string{"value": value}); err != nil {
		t.Fatal(err)
	}
	if !bytes.HasSuffix(s.written, []byte("/></data>\n")) || bytes.Contains(s.written, []byte("</patch>")) {
		t.Fatalf("not an empty legacy command element: %s", s.written)
	}
	var parsed xmlElement
	if err := xml.Unmarshal(s.written, &parsed); err != nil {
		t.Fatal(err)
	}
	attrs, err := attrsOf(parsed.Children[0])
	if err != nil || attrs["value"] != value {
		t.Fatalf("attribute escaping changed value: %v %q", err, attrs["value"])
	}
}

type delayedConfigureTransport struct {
	prefix, suffix []byte
	ready          time.Time
	writes         int
}

func (s *delayedConfigureTransport) Write(_ context.Context, b []byte) (int, error) {
	s.writes++
	if s.writes != 1 {
		return 0, errors.New("duplicate configure queued while its response was in progress")
	}
	s.ready = time.Now().Add(300 * time.Millisecond)
	return len(b), nil
}

func (s *delayedConfigureTransport) Read(ctx context.Context, b []byte) (int, error) {
	if s.writes == 0 {
		return 0, context.DeadlineExceeded
	}
	if len(s.prefix) != 0 {
		n := copy(b, s.prefix)
		s.prefix = s.prefix[n:]
		return n, nil
	}
	if len(s.suffix) == 0 {
		return 0, context.DeadlineExceeded
	}
	if delay := time.Until(s.ready); delay > 0 {
		timer := time.NewTimer(delay)
		defer timer.Stop()
		select {
		case <-ctx.Done():
			return 0, ctx.Err()
		case <-timer.C:
		}
	}
	n := copy(b, s.suffix)
	s.suffix = s.suffix[n:]
	return n, nil
}

func (s *delayedConfigureTransport) Close() error { return nil }

func TestConfigureProgressWaitsWithoutDuplicateOUT(t *testing.T) {
	ack := xmlResponse(`value="ACK" MaxPayloadSizeToTargetInBytes="8192"`)
	for _, tc := range []struct {
		name           string
		prefix, suffix []byte
	}{
		{"storage-logs", xmlLog("Initializing eMMC storage"), ack},
		{"fragmented-ack", ack[:17], ack[17:]},
	} {
		t.Run(tc.name, func(t *testing.T) {
			s := &delayedConfigureTransport{prefix: tc.prefix, suffix: tc.suffix}
			f := NewFirehose(s, FirehoseOptions{MaxPayloadSize: 8192, Timeout: time.Second})
			if err := f.Configure(context.Background()); err != nil {
				t.Fatal(err)
			}
			if s.writes != 1 || !f.configured || len(f.w.pending) != 0 {
				t.Fatal("configure was resent or did not finish cleanly")
			}
		})
	}
}

func TestFirehoseStorageDigest(t *testing.T) {
	const hash = "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
	const other = "1123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
	command := []byte("<?xml version=\"1.0\" encoding=\"UTF-8\"?>\n" +
		"<data><getsha256digest SECTOR_SIZE_IN_BYTES=\"512\" num_partition_sectors=\"8\" physical_partition_number=\"0\" start_sector=\"2048\"/></data>\n")
	ack := xmlResponse(`value="ACK" rawmode="false"`)
	cases := []struct {
		name        string
		reply       []byte
		want        string
		unsupported bool
	}{
		{"attribute", xmlResponse(`value="ACK" SHA256="` + hash + `"`), hash, false},
		{"trailing log", append(append([]byte{}, ack...), xmlLog("SHA256: "+hash)...), hash, false},
		{"missing", ack, "", true},
		{"nak", xmlResponse(`value="NAK"`), "", true},
		{"conflicting", append(xmlResponse(`value="ACK" Digest="`+hash+`"`), xmlLog("SHA256: "+other)...), "", false},
		{"wrong mode", xmlResponse(`value="ACK" rawmode="true"`), "", false},
		{"transport timeout", nil, "", false},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			transport := &transcriptTransport{steps: []transcriptStep{{command, tc.reply}}}
			firehose := NewFirehose(transport, FirehoseOptions{})
			firehose.configured = true
			firehose.logs = []string{"old log: " + hash}
			sum, err := firehose.Digest(context.Background(), 0, 2048, 8, 512)
			if tc.want != "" {
				if err != nil || fmt.Sprintf("%x", sum) != tc.want {
					t.Fatal(sum, err)
				}
			} else if err == nil || errors.Is(err, ErrDigestUnsupported) != tc.unsupported {
				t.Fatal(err)
			}
			transport.done(t)
		})
	}
}
