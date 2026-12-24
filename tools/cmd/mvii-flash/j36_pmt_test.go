package main

import (
	"bytes"
	"context"
	"crypto/sha256"
	"encoding/binary"
	"fmt"
	"io"
	"os"
	"path/filepath"
	"testing"
)

// Reconstruct just the two PMT pages from the older 4 GB J36. Offsets here
// are byte addresses in each hardware region. BMTPOOL is a reserved marker.
func olderJ36PMT(t *testing.T) []byte {
	t.Helper()
	data := make([]byte, 8192)
	copy(data, "1vTP1.1\x00")
	entries := []struct {
		name         string
		offset, size uint64
	}{
		{"PRELOADER", 0, 0x40000}, {"MBR", 0, 0x80000}, {"EBR1", 0x80000, 0x80000},
		{"PRO_INFO", 0x100000, 0x300000}, {"NVRAM", 0x400000, 0x500000},
		{"PROTECT_F", 0x900000, 0xa00000}, {"PROTECT_S", 0x1300000, 0xa00000},
		{"SECCFG", 0x1d00000, 0x40000}, {"UBOOT", 0x1d40000, 0x200000},
		{"BOOTIMG", 0x1f40000, 0x900000}, {"RECOVERY", 0x2840000, 0xa00000},
		{"SEC_RO", 0x3240000, 0x600000}, {"MISC", 0x3840000, 0x80000},
		{"LOGO", 0x38c0000, 0x800000}, {"EBR2", 0x40c0000, 0x80000},
		{"FRP", 0x4140000, 0x100000}, {"EXPDB", 0x4240000, 0xdc0000},
		{"ANDROID", 0x5000000, 0x4b000000}, {"CACHE", 0x50000000, 0x1a800000},
		{"USRDATA", 0x6a800000, 0x7d300000}, {"BMTPOOL", 0xffff00a8, 0x1500000},
	}
	for i, e := range entries {
		row := data[8+i*96:]
		writePMTTestEntry(row, e.name, e.size, e.offset)
		row[72] = 8
		if i == 0 {
			row[72] = 1
		}
	}
	copy(data[0xff8:], "\x01\x03\x01\x011vTP")
	copy(data[4096:], data[:4096])
	copy(data[4096:], "1TPM")
	copy(data[0x1ff8:], "\x01\x03\x00\x011TPM")
	if fmt.Sprintf("%x", sha256.Sum256(data)) != "60f5296671f8dd13a3fa3c5f765075d3816a9d7b9075999e58519bdb357f00e8" {
		t.Fatal("fixture differs from the 8 KiB read at USER 0xe8f00000")
	}
	return data
}

func TestOlderJ36LKPreflight(t *testing.T) {
	checkJ36LKPreflight(t, olderJ36PMT(t))
}

func zeroSizeBMTPOOLPMT(t *testing.T) []byte {
	t.Helper()
	data := olderJ36PMT(t)
	for _, page := range []int{0, j36PMTBlock} {
		binary.LittleEndian.PutUint64(data[page+0x788+64:], 0)
	}
	return data
}

func TestJ36ZeroSizeBMTPOOLPreflight(t *testing.T) {
	checkJ36LKPreflight(t, zeroSizeBMTPOOLPMT(t))
}

func checkJ36LKPreflight(t *testing.T, data []byte) {
	t.Helper()
	opts, err := parseBoardOptions([]string{"j36-ultra", "lk", "--reboot"})
	if err != nil || opts.action != "splash" || !opts.reboot {
		t.Fatalf("LK alias: %+v %v", opts, err)
	}
	if _, err := parseBoardOptions([]string{"alcatel-pixi7", "lk"}); err == nil {
		t.Fatal("LK accepted for Pixi")
	}
	parts, err := parseJ36PMT11(data, 0xe8f00000, 0xe9000000)
	if err != nil || len(parts) != 19 {
		t.Fatalf("USER map: %+v %v", parts, err)
	}
	if parts[0].Name != "MBR" || parts[18].Name != "USRDATA" || parts[7].Name != "UBOOT" ||
		parts[7].Source != "PMT@0xe8f00000" || parts[8].Name != "BOOTIMG" || parts[8].Offset != 0x1f40000 {
		t.Fatalf("bad USER mapping: %+v", parts)
	}
	// The sparse device rejects every command except READ. Exercise the
	// actual splash preflight, including capacity discovery and all 32
	// reads that back up the 2 MiB UBOOT before any write is permitted.
	port := &partitionProbeTestPort{t: t, pmt11: data}
	plan := &boardFlashPlan{options: opts, backupBase: t.TempDir(), capacity: 0x200000, bytes: 250880,
		selected: boardImageRecord{Partition: "UBOOT", StartSector: 0x1d40000 / 512, PartitionSectors: 0x200000 / 512}}
	seq, err := prepareJ36SplashWrite(context.Background(), plan, &mtkSerialClient{port: port}, 1, io.Discard)
	if err != nil || seq != 37 || plan.splashBaseline == nil {
		t.Fatalf("preflight: seq=%d err=%v", seq, err)
	}
	for i, off := range port.offsets[4:] {
		if off != 0x1d40000+uint64(i)*0x10000 {
			t.Fatalf("read %d at %#x", i, off)
		}
	}
	files, err := filepath.Glob(filepath.Join(plan.backupBase, "splash-original-*", "original.bin"))
	if err != nil || len(files) != 1 {
		t.Fatalf("backup: %v %v", files, err)
	}
	if info, err := os.Stat(files[0]); err != nil || info.Size() != 0x200000 {
		t.Fatal("incomplete backup")
	}
}

func TestJ36ZeroSizeBMTPOOLRejectsBadPMT(t *testing.T) {
	if _, err := parseJ36PMT11(zeroSizeBMTPOOLPMT(t), 0xe9f00000, 0xea000000); err == nil {
		t.Fatal("accepted an implicit tail on an unknown eMMC geometry")
	}
	for _, tc := range []struct {
		name  string
		at    int
		value uint64
	}{
		{"wrong region", 0x788 + 72, 1},
		{"wrong marker", 0x788 + 80, 0},
		{"data after marker", 0x788 + 96, 1},
		{"USRDATA overlaps reserved tail", 0x728 + 64, 0x7d300200},
		{"empty PRELOADER", 8 + 64, 0},
		{"empty UBOOT", 0x308 + 64, 0},
	} {
		t.Run(tc.name, func(t *testing.T) {
			data := zeroSizeBMTPOOLPMT(t)
			for _, page := range []int{0, j36PMTBlock} {
				binary.LittleEndian.PutUint64(data[page+tc.at:], tc.value)
			}
			if _, err := parseJ36PMT11(data, 0xe8f00000, 0xe9000000); err == nil {
				t.Fatal("accepted invalid PMT")
			}
		})
	}
}

func TestOlderJ36RejectsBadPMT(t *testing.T) {
	good := olderJ36PMT(t)
	for _, n := range []int{0, 4, 4096, 8191} {
		if _, err := parseJ36PMT11(good[:n], 0xe8f00000, 0xe9000000); err == nil {
			t.Fatalf("accepted %d bytes", n)
		}
	}
	if _, err := parseJ36PMT11(good, 0, 0xe9000000); err == nil {
		t.Fatal("accepted wrong table location")
	}
	for _, tc := range []struct {
		name    string
		at      int
		value   uint64
		oneCopy bool
	}{
		{"version", 4, 0, true}, {"trailer", 0xffc, 0, true}, {"mirror", 0x1000, 0, true},
		{"sequence", 0x1ff8, 0, true}, {"conflict", 0x1308 + 80, 0x1d40200, true},
		{"wrong region", 0x308 + 72, 1, false}, {"zero size", 0x308 + 64, 0, false},
		{"overflow", 0x308 + 64, ^uint64(511), false}, {"wrong size", 0x308 + 64, 0x100000, false},
		{"overlap", 0x368 + 80, 0x1d60000, false}, {"invalid BMTPOOL", 0x788 + 80, 0, false},
		{"BMTPOOL mismatch", 0x788 + 64, 0, true}, {"short BMTPOOL", 0x788 + 64, 0x200, false},
		{"hidden entries", 0x308, 0, false}, {"duplicate", 0x368, 0x544f4f4255, false},
	} {
		t.Run(tc.name, func(t *testing.T) {
			d := bytes.Clone(good)
			binary.LittleEndian.PutUint64(d[tc.at:], tc.value)
			if !tc.oneCopy {
				binary.LittleEndian.PutUint64(d[4096+tc.at:], tc.value)
			}
			port := &partitionProbeTestPort{t: t, pmt11: d}
			client := &mtkSerialClient{port: port}
			parts, _, err := client.readMTKFeedLivePartitions(1)
			if err == nil && validateJ36SplashPartitions(parts) == nil {
				t.Fatalf("authorized bad LK target: %+v", parts)
			}
			if len(port.offsets) != 4 {
				t.Fatalf("unexpected reads: %x", port.offsets)
			}
		})
	}
}
