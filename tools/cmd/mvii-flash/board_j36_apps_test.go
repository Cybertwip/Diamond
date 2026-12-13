// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package main

import (
	"encoding/binary"
	"os"
	"path/filepath"
	"strings"
	"testing"
)

func TestJ36SharedAppsReleaseExtent(t *testing.T) {
	f := newBoardFixture(t, "j36-ultra")
	apps := f.release.Images["apps"]
	apps.Filename, apps.Partition = sharedAppsName, "DIAMOND_APPS"
	apps.StartSector, apps.PartitionSectors = 80<<20/512, 1712<<20/512
	apps.SizeBytes = 1201 << 20
	f.release.Images["apps"] = apps
	if err := validateBoardRelease(f.release, f.release.Board); err != nil {
		t.Fatal(err)
	}
	for name, change := range map[string]func(*boardImageRecord){
		"legacy": func(a *boardImageRecord) { a.Filename = "diamond-apps.img" },
		"small":  func(a *boardImageRecord) { a.SizeBytes = 1200 << 20 },
		"start":  func(a *boardImageRecord) { a.StartSector++ },
		"length": func(a *boardImageRecord) { a.PartitionSectors++ },
	} {
		t.Run(name, func(t *testing.T) {
			wrong := apps
			change(&wrong)
			f.release.Images["apps"] = wrong
			if validateBoardRelease(f.release, f.release.Board) == nil {
				t.Fatal("accepted invalid Diamond apps extent")
			}
		})
	}
	apps.SizeBytes = 1713 << 20
	f.release.Images["apps"] = apps
	f.write(t)
	if _, err := prepareBoardFlash(f.root, f.options("diamond")); err != nil {
		t.Fatal(err)
	}
	if _, err := prepareBoardFlash(f.root, f.options("apps")); err == nil || !strings.Contains(err.Error(), "DIAMOND_APPS partition") {
		t.Fatalf("expected partition limit before opening image, got %v", err)
	}
}

func TestJ36ExpandedAppsValidation(t *testing.T) {
	f := newBoardFixture(t, "j36-ultra")
	// Validate the headers independently of the file size and digest checks
	// in selectImage, without hashing a multi-gigabyte fixture.
	const blocks = 1200 << 20 / 4096
	apps := f.release.Images["apps"]
	apps.Filename, apps.Partition = sharedAppsName, "DIAMOND_APPS"
	apps.PartitionSectors, apps.SizeBytes = j36DiamondAppsSize/512, boardSealedAppsBytes(blocks)
	f.release.Images["apps"] = apps
	plan := boardFlashPlan{options: f.options("apps"), release: f.release, selected: apps,
		image: filepath.Join(f.dir, sharedAppsName), bytes: apps.SizeBytes, imageHash: apps.SHA256}
	header := boardTestApps()[:2048]
	copy(header, "DMAPP003")
	header[8], header[9] = 32, 1
	binary.LittleEndian.PutUint32(header[1028:], blocks)
	if err := os.WriteFile(plan.image, header, 0600); err != nil {
		t.Fatal(err)
	}
	if err := plan.validateApps(nil); err != nil {
		t.Fatal(err)
	}
	for name, mutate := range map[string]func(*boardFlashPlan, []byte){
		"raw override":   func(p *boardFlashPlan, _ []byte) { p.options.imagePath = p.image },
		"wrong digest":   func(p *boardFlashPlan, _ []byte) { p.imageHash = strings.Repeat("0", 64) },
		"missing marker": func(_ *boardFlashPlan, b []byte) { b[0] = 0 },
		"arm64":          func(_ *boardFlashPlan, b []byte) { b[8] = 64 },
		"unversioned":    func(_ *boardFlashPlan, b []byte) { b[9] = 0 },
		"pending":        func(_ *boardFlashPlan, b []byte) { copy(b[512:], "DMPEND03") },
		"no hash tree":   func(p *boardFlashPlan, b []byte) { binary.LittleEndian.PutUint32(b[1028:], uint32(p.bytes/4096)) },
	} {
		t.Run(name, func(t *testing.T) {
			p, b := plan, append([]byte(nil), header...)
			mutate(&p, b)
			if err := os.WriteFile(p.image, b, 0600); err != nil {
				t.Fatal(err)
			}
			if p.validateApps(nil) == nil {
				t.Fatal("accepted invalid expanded apps image")
			}
		})
	}
}

func TestVerifyDiamondAppsExtent(t *testing.T) {
	readTable := func(name string) []byte {
		t.Helper()
		data, err := os.ReadFile(filepath.Join("../../../analysis/j36-ultra", name))
		if err != nil || len(data) != 512 {
			t.Fatalf("expected 512-byte %s fixture, got %d, %v", name, len(data), err)
		}
		return data
	}
	mbr, ebr1, ebr2 := readTable("MBR"), readTable("EBR1"), readTable("EBR2")
	const minSectors = (1792 + 21) << 20 / 512
	for _, tc := range []struct {
		name             string
		sectors          uint64
		change1, change2 int
		wantErr          string
	}{
		{"captured geometry", minSectors, 0, 0, ""},
		{"short by one sector", minSectors - 1, 0, 0, "reserved tail"},
		{"first signature", minSectors, 510, 0, "CACHE"},
		{"cache type", minSectors, 482, 0, "CACHE"},
		{"cache start", minSectors, 486, 0, "CACHE"},
		{"cache length", minSectors, 490, 0, "CACHE"},
		{"link type", minSectors, 498, 0, "CACHE"},
		{"link start", minSectors, 502, 0, "CACHE"},
		{"second signature", minSectors, 0, 511, "USRDATA"},
		{"userdata type", minSectors, 0, 450, "USRDATA"},
		{"userdata start", minSectors, 0, 454, "USRDATA"},
		{"userdata length", minSectors, 0, 458, "USRDATA"},
	} {
		t.Run(tc.name, func(t *testing.T) {
			first, second := append([]byte(nil), ebr1...), append([]byte(nil), ebr2...)
			if tc.change1 != 0 {
				first[tc.change1] ^= 1
			}
			if tc.change2 == 458 {
				binary.LittleEndian.PutUint32(second[458:], (1792-1704)<<20/512-1)
			} else if tc.change2 != 0 {
				second[tc.change2] ^= 1
			}
			port := &recoveryProbeTestPort{t: t}
			exchange := func(request uint16, data []byte, response uint16, reply []byte) {
				seq := uint32(len(port.writes) + 1)
				port.writes = append(port.writes, encodeMTKFeedFrame(request, seq, data))
				port.replies = append(port.replies, encodeMTKFeedFrame(response, seq, reply))
			}
			read := func(offset uint64, table []byte) {
				req := buildMTKFeedReadPayload(offset, 512, uint32(mtkLegacyEMMCPartUser), 512)
				exchange(mtkFeedFrameRead, req, mtkFeedFrameReadData, append(req[:12:12], table...))
			}
			read(0, mbr)
			read(0x80000, ebr1)
			capacity := make([]byte, 16)
			binary.LittleEndian.PutUint32(capacity[4:], 512)
			binary.LittleEndian.PutUint64(capacity[8:], tc.sectors)
			exchange(mtkFeedFrameUserCapacity, nil, mtkFeedFrameUserCapacityData, capacity)
			if tc.sectors >= minSectors {
				read(0x80000, first)
				if tc.change1 == 0 {
					read(0x20600*512, second)
				}
			}
			wantNext := uint32(len(port.writes) + 1)
			client := &mtkSerialClient{port: port}
			next, err := verifyAppsSlot(client, 1)
			if err != nil {
				t.Fatal(err)
			}
			next, err = verifyDiamondAppsExtent(client, next)
			if (err == nil) != (tc.wantErr == "") || err != nil && !strings.Contains(err.Error(), tc.wantErr) {
				t.Fatalf("expected %q, got %v", tc.wantErr, err)
			}
			if next != wantNext || len(port.writes) != 0 || port.response.Len() != 0 {
				t.Fatalf("expected all reads consumed at sequence %d, got %d", wantNext, next)
			}
		})
	}
}
