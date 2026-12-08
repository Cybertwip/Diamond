// SPDX-License-Identifier: BSD-3-Clause
// Copyright (c) 2026, Cybertwip contributors.

package qdl

import (
	"bytes"
	"context"
	"encoding/binary"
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
	return []byte(fmt.Sprintf("<?xml version=\"1.0\" encoding=\"UTF-8\"?>\n<data><configure MaxPayloadSizeToTargetInBytes=\"%d\" MemoryName=\"emmc\" SkipStorageInit=\"0\" Verbose=\"0\" ZlpAwareHost=\"1\"></configure></data>", size))
}
func programXML(start string, sectors int) []byte {
	return []byte(fmt.Sprintf("<?xml version=\"1.0\" encoding=\"UTF-8\"?>\n<data><program SECTOR_SIZE_IN_BYTES=\"512\" num_partition_sectors=\"%d\" physical_partition_number=\"0\" start_sector=\"%s\"></program></data>", sectors, start))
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
		{[]byte("<?xml version=\"1.0\" encoding=\"UTF-8\"?>\n<data><patch SECTOR_SIZE_IN_BYTES=\"512\" byte_offset=\"16\" filename=\"DISK\" physical_partition_number=\"0\" size_in_bytes=\"4\" start_sector=\"1\" value=\"CRC32(1,92)\"></patch></data>"), xmlResponse(`value="ACK"`)},
		{[]byte("<?xml version=\"1.0\" encoding=\"UTF-8\"?>\n<data><power value=\"reset\"></power></data>"), xmlResponse(`value="ACK"`)},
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

func TestFirehoseReadPreservesCoalescedBinaryAndACK(t *testing.T) {
	data := bytes.Repeat([]byte{0x9a}, 512)
	copy(data, []byte("\x00\n\r\t <data>this is binary</data>"))
	reply := append(xmlResponse(`value="ACK" rawmode="true"`), data...)
	reply = append(reply, xmlResponse(`value="ACK" rawmode="false"`)...)
	s := &transcriptTransport{steps: []transcriptStep{
		{configureXML(1048576), xmlResponse(`value="ACK"`)},
		{[]byte("<?xml version=\"1.0\" encoding=\"UTF-8\"?>\n<data><read SECTOR_SIZE_IN_BYTES=\"512\" num_partition_sectors=\"1\" physical_partition_number=\"0\" start_sector=\"4\"></read></data>"), reply},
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
