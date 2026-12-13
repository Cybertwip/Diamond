// SPDX-License-Identifier: BSD-3-Clause
// Copyright (c) 2026, Cybertwip contributors.

package qdl

import (
	"bytes"
	"context"
	"encoding/binary"
	"fmt"
	"hash/crc32"
	"os"
	"path/filepath"
	"strings"
	"testing"
)

func loadTestPlan(t *testing.T, dir, xmlText string) (*Plan, error) {
	t.Helper()
	path := filepath.Join(dir, "rawprogram.xml")
	if err := os.WriteFile(path, []byte(xmlText), 0600); err != nil {
		t.Fatal(err)
	}
	return LoadPlan([]string{path}, nil)
}

func TestProgramRangeBoundToOriginalPlan(t *testing.T) {
	dir := t.TempDir()
	if err := os.WriteFile(filepath.Join(dir, "boot.img"), make([]byte, 4096), 0600); err != nil {
		t.Fatal(err)
	}
	p, err := loadTestPlan(t, dir, `<data><program filename="boot.img" start_sector="100" num_partition_sectors="8" physical_partition_number="0" SECTOR_SIZE_IN_BYTES="512"/></data>`)
	if err != nil {
		t.Fatal(err)
	}
	for _, r := range [][2]uint64{{1, 512}, {0, 0}, {0, 1}, {512, 4096}, {4096, 512}, {512, ^uint64(0) - 511}} {
		if _, err := p.ProgramRange(r[0], r[1]); err == nil {
			t.Fatalf("accepted %v", r)
		}
	}
	sub, err := p.ProgramRange(1024, 1536)
	if err != nil || sub.Validate() != nil || sub.TotalBytes != 1536 || sub.Operations[0].StartSector != "102" ||
		sub.Operations[0].FileOffset != 1024 || sub.Operations[0].NumSectors != 3 {
		t.Fatal(sub, err)
	}
	sub.Operations[0].StartSector = "101"
	if sub.Validate() == nil || p.Validate() != nil {
		t.Fatal("derived plan did not have an independent seal")
	}
}

func TestPreflightRejectsMissingOversizeOverflowAndUnknownCommands(t *testing.T) {
	dir := t.TempDir()
	if err := os.WriteFile(filepath.Join(dir, "boot.img"), bytes.Repeat([]byte{1}, 513), 0600); err != nil {
		t.Fatal(err)
	}
	valid := `<program SECTOR_SIZE_IN_BYTES="512" physical_partition_number="0" start_sector="40" num_partition_sectors="2" filename="boot.img"/>`
	for _, tc := range []struct{ name, body, want string }{
		{"missing", valid + `<program SECTOR_SIZE_IN_BYTES="512" physical_partition_number="0" start_sector="60" num_partition_sectors="2" filename="missing.img"/>`, "missing"},
		{"oversize", strings.Replace(valid, `num_partition_sectors="2"`, `num_partition_sectors="1"`, 1), "refusing truncation"},
		{"offset", strings.Replace(valid, `filename="boot.img"`, `filename="boot.img" file_sector_offset="2"`, 1), "end of image"},
		{"sector-overflow", strings.Replace(valid, `start_sector="40"`, `start_sector="18446744073709551615"`, 1), "overflow"},
		{"integer-overflow", strings.Replace(valid, `start_sector="40"`, `start_sector="18446744073709551616"`, 1), "numeric expression"},
		{"duplicate-attribute", strings.Replace(valid, `filename="boot.img"`, `filename="boot.img" filename="missing.img"`, 1), "duplicate"},
		{"unknown-command", valid + `<ufs provisioning="true"/>`, "unsupported flash operation"},
		{"missing-program-filename", strings.Replace(valid, ` filename="boot.img"`, "", 1), "missing filename"},
		{"missing-patch-filename", valid + `<patch SECTOR_SIZE_IN_BYTES="512" physical_partition_number="0" start_sector="1" byte_offset="16" size_in_bytes="4" value="1"/>`, "missing filename"},
		{"external-entity", strings.Replace(valid, `filename="boot.img"`, `filename="&external;"`, 1), "entity"},
		{"whole-disk-erase", `<erase SECTOR_SIZE_IN_BYTES="512" physical_partition_number="0" start_sector="0" num_partition_sectors="0"/>`, "zero or overflowing"},
		{"nand", strings.Replace(valid, `filename="boot.img"`, `filename="boot.img" PAGES_PER_BLOCK="64"`, 1), "NAND"},
	} {
		t.Run(tc.name, func(t *testing.T) {
			_, err := loadTestPlan(t, dir, "<data>"+tc.body+"</data>")
			if err == nil || !strings.Contains(err.Error(), tc.want) {
				t.Fatalf("wanted %q, got %v", tc.want, err)
			}
		})
	}
}

func TestPreflightRejectsModifiedPlanAndFileBeforeWriting(t *testing.T) {
	dir := t.TempDir()
	image := filepath.Join(dir, "boot.img")
	if err := os.WriteFile(image, []byte("boot image"), 0600); err != nil {
		t.Fatal(err)
	}
	x := `<data><program SECTOR_SIZE_IN_BYTES="512" physical_partition_number="0" start_sector="40" num_partition_sectors="2" filename="boot.img"/></data>`
	p, err := loadTestPlan(t, dir, x)
	if err != nil {
		t.Fatal(err)
	}
	if p.TotalBytes != 512 || p.Operations[0].DataBytes != 10 {
		t.Fatalf("incorrect plan %+v", p)
	}
	p.Operations[0].StartSector = "0"
	s := &transcriptTransport{}
	f := NewFirehose(s, FirehoseOptions{})
	f.configured = true
	f.payload = 512
	if err := f.Execute(context.Background(), p); err == nil || !strings.Contains(err.Error(), "changed after preflight") {
		t.Fatalf("got %v", err)
	}
	p, err = loadTestPlan(t, dir, x)
	if err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(image, []byte("changed-size"), 0600); err != nil {
		t.Fatal(err)
	}
	if err := f.Execute(context.Background(), p); err == nil || !strings.Contains(err.Error(), "changed after preflight") {
		t.Fatalf("got %v", err)
	}
	if len(s.written) != 0 {
		t.Fatal("hardware write before complete revalidation")
	}
}

func TestPatchExpressionsAndLayoutEntries(t *testing.T) {
	dir := t.TempDir()
	x := `<patches><program filename="" label="userdata"/><patch filename="gpt_main0.bin"/><patch SECTOR_SIZE_IN_BYTES="512" physical_partition_number="0" start_sector="NUM_DISK_SECTORS-1." byte_offset="16" size_in_bytes="4" filename="DISK" value="CRC32(NUM_DISK_SECTORS-1.,92.)"/></patches>`
	p, err := loadTestPlan(t, dir, x)
	if err != nil {
		t.Fatal(err)
	}
	if len(p.Skipped) != 2 || len(p.Operations) != 1 || p.TotalBytes != 0 {
		t.Fatalf("incorrect skips/patches: %+v", p)
	}
	for _, value := range []string{"CRC33(1,2)", "-1", "CRC32(1,18446744073709551616)", "NUM_DISK_SECTORS-18446744073709551616.", "18446744073709551616", "4294967296"} {
		bad := strings.Replace(x, "CRC32(NUM_DISK_SECTORS-1.,92.)", value, 1)
		if _, err := loadTestPlan(t, dir, bad); err == nil {
			t.Fatalf("accepted invalid patch value %q", value)
		}
	}
}

func sparseFixture() ([]byte, []byte, []byte, []byte) {
	raw1 := bytes.Repeat([]byte{0x11}, 512)
	raw2 := bytes.Repeat([]byte{0x22}, 512)
	fill := bytes.Repeat([]byte{0x11, 0x22, 0x33, 0x44}, 128)
	logical := append(append(append(append([]byte{}, raw1...), fill...), make([]byte, 512)...), raw2...)
	checksum := crc32.ChecksumIEEE(logical)
	header := make([]byte, 28)
	binary.LittleEndian.PutUint32(header, sparseMagic)
	binary.LittleEndian.PutUint16(header[4:], 1)
	binary.LittleEndian.PutUint16(header[8:], 28)
	binary.LittleEndian.PutUint16(header[10:], 12)
	binary.LittleEndian.PutUint32(header[12:], 512)
	binary.LittleEndian.PutUint32(header[16:], 4)
	binary.LittleEndian.PutUint32(header[20:], 5)
	binary.LittleEndian.PutUint32(header[24:], checksum)
	chunk := func(typ uint16, blocks uint32, payload []byte) []byte {
		b := make([]byte, 12)
		binary.LittleEndian.PutUint16(b, typ)
		binary.LittleEndian.PutUint32(b[4:], blocks)
		binary.LittleEndian.PutUint32(b[8:], uint32(12+len(payload)))
		return append(b, payload...)
	}
	data := append(header, chunk(0xcac1, 1, raw1)...)
	data = append(data, chunk(0xcac2, 1, []byte{0x11, 0x22, 0x33, 0x44})...)
	data = append(data, chunk(0xcac3, 1, nil)...)
	data = append(data, chunk(0xcac1, 1, raw2)...)
	crc := make([]byte, 4)
	binary.LittleEndian.PutUint32(crc, checksum)
	data = append(data, chunk(0xcac4, 0, crc)...)
	return data, raw1, fill, raw2
}

func TestSparseGapsFillsChecksumsAndProtocol(t *testing.T) {
	dir := t.TempDir()
	data, raw1, fill, raw2 := sparseFixture()
	if err := os.WriteFile(filepath.Join(dir, "system.img"), data, 0600); err != nil {
		t.Fatal(err)
	}
	x := `<data><program SECTOR_SIZE_IN_BYTES="512" physical_partition_number="0" start_sector="100" num_partition_sectors="4" filename="system.img" sparse="true"/></data>`
	p, err := loadTestPlan(t, dir, x)
	if err != nil {
		t.Fatal(err)
	}
	if p.TotalBytes != 1536 || len(p.Operations) != 3 {
		t.Fatalf("incorrect sparse plan %+v", p)
	}
	for i, start := range []string{"100", "101", "103"} {
		if p.Operations[i].StartSector != start {
			t.Fatalf("op %d wrote sparse gap", i)
		}
	}
	if p.Operations[1].FillValue == nil || *p.Operations[1].FillValue != 0x44332211 {
		t.Fatal("incorrect sparse fill")
	}
	steps := []transcriptStep{{configureXML(1048576), xmlResponse(`value="ACK"`)}}
	for i, raw := range [][]byte{raw1, fill, raw2} {
		steps = append(steps, transcriptStep{programXML(p.Operations[i].StartSector, 1), xmlResponse(`value="ACK" rawmode="true"`)}, transcriptStep{raw, xmlResponse(`value="ACK" rawmode="false"`)})
	}
	s := &transcriptTransport{steps: steps}
	f := NewFirehose(s, FirehoseOptions{})
	if err := f.Configure(context.Background()); err != nil {
		t.Fatal(err)
	}
	if err := f.Execute(context.Background(), p); err != nil {
		t.Fatal(err)
	}
	s.done(t)
}

func TestSparseMalformedInputRejected(t *testing.T) {
	good, _, _, _ := sparseFixture()
	for _, tc := range []struct {
		name   string
		mutate func([]byte) []byte
	}{
		{"truncated", func(b []byte) []byte { return b[:len(b)-1] }},
		{"short-header", func(b []byte) []byte { binary.LittleEndian.PutUint16(b[8:], 4); return b }},
		{"block-total", func(b []byte) []byte { binary.LittleEndian.PutUint32(b[16:], 3); return b }},
		{"raw-size", func(b []byte) []byte { binary.LittleEndian.PutUint32(b[36:], 20); return b }},
		{"checksum", func(b []byte) []byte { b[40] ^= 1; return b }},
		{"unknown-type", func(b []byte) []byte { binary.LittleEndian.PutUint16(b[28:], 0xcaff); return b }},
		{"trailing", func(b []byte) []byte { return append(b, 0) }},
	} {
		t.Run(tc.name, func(t *testing.T) {
			dir := t.TempDir()
			data := tc.mutate(append([]byte(nil), good...))
			if err := os.WriteFile(filepath.Join(dir, "system.img"), data, 0600); err != nil {
				t.Fatal(err)
			}
			x := fmt.Sprintf(`<data><program SECTOR_SIZE_IN_BYTES="512" physical_partition_number="0" start_sector="100" num_partition_sectors="4" filename="system.img" sparse="true"/></data>`)
			if _, err := loadTestPlan(t, dir, x); err == nil {
				t.Fatal("accepted malformed sparse image")
			}
		})
	}
}
