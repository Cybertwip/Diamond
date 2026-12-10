// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package main

import (
	"bytes"
	"context"
	"crypto/sha256"
	"encoding/binary"
	"encoding/hex"
	"encoding/json"
	"hash/crc32"
	"io"
	"os"
	"powerengine/deployment/internal/qdl"
	"strings"
	"testing"
	"unicode/utf16"
)

func modelFixture(t *testing.T) boardRelease {
	t.Helper()
	data, err := os.ReadFile("../../../device/alcatel-9006w/device.json")
	if err != nil {
		t.Fatal(err)
	}
	var model struct {
		ID       string             `json:"id"`
		Identity boardModelIdentity `json:"identity"`
		Storage  json.RawMessage    `json:"storage"`
	}
	if err = json.Unmarshal(data, &model); err != nil {
		t.Fatal(err)
	}
	f := newBoardFixture(t, "alcatel-pixi7")
	r := f.release
	r.Layout.DiskGUID = ""
	r.Layout.Primary = boardGPTRecord{}
	r.Layout.Backup = boardGPTRecord{}
	if err = json.Unmarshal(model.Storage, &r.Layout); err != nil {
		t.Fatal(err)
	}
	r.Layout.Schema = "diamond.device-layout.v1"
	r.Layout.Validation = "model-gpt-crc"
	r.Layout.ModelID = model.ID
	r.Layout.Identity = model.Identity
	sum := sha256.Sum256(data)
	r.Layout.ProfileSHA = hex.EncodeToString(sum[:])
	r.Layout.Primary = boardGPTRecord{StartSector: 0, NumSectors: 11}
	r.Layout.Backup = boardGPTRecord{StartSector: 15269855, NumSectors: 33}
	for action, image := range r.Images {
		for _, p := range r.Layout.Partitions {
			if p.Name == image.Partition {
				image.StartSector = p.Start
				image.PartitionSectors = p.Count
				r.Images[action] = image
			}
		}
	}
	return r
}
func modelGPT(t *testing.T, r boardRelease, unit byte) ([]byte, []byte) {
	t.Helper()
	entries := make([]byte, 36*128)
	for _, p := range r.Layout.Partitions {
		e := entries[(p.Number-1)*128 : p.Number*128]
		raw, err := hex.DecodeString(strings.ReplaceAll(p.TypeGUID, "-", ""))
		if err != nil {
			t.Fatal(err)
		}
		binary.LittleEndian.PutUint32(e[:4], binary.BigEndian.Uint32(raw[:4]))
		binary.LittleEndian.PutUint16(e[4:6], binary.BigEndian.Uint16(raw[4:6]))
		binary.LittleEndian.PutUint16(e[6:8], binary.BigEndian.Uint16(raw[6:8]))
		copy(e[8:16], raw[8:16])
		e[16] = unit
		e[17] = byte(p.Number)
		binary.LittleEndian.PutUint64(e[32:40], p.Start)
		binary.LittleEndian.PutUint64(e[40:48], p.Start+p.Count-1)
		binary.LittleEndian.PutUint64(e[48:56], p.Attributes)
		for i, w := range utf16.Encode([]rune(p.Name)) {
			binary.LittleEndian.PutUint16(e[56+2*i:], w)
		}
	}
	header := func(at, alternate, array uint64) []byte {
		h := make([]byte, 512)
		copy(h, "EFI PART")
		binary.LittleEndian.PutUint32(h[8:12], 65536)
		binary.LittleEndian.PutUint32(h[12:16], 92)
		binary.LittleEndian.PutUint64(h[24:32], at)
		binary.LittleEndian.PutUint64(h[32:40], alternate)
		binary.LittleEndian.PutUint64(h[40:48], 34)
		binary.LittleEndian.PutUint64(h[48:56], 15269854)
		h[56] = unit
		binary.LittleEndian.PutUint64(h[72:80], array)
		binary.LittleEndian.PutUint32(h[80:84], 36)
		binary.LittleEndian.PutUint32(h[84:88], 128)
		binary.LittleEndian.PutUint32(h[88:92], crc32.ChecksumIEEE(entries))
		binary.LittleEndian.PutUint32(h[16:20], crc32.ChecksumIEEE(h[:92]))
		return h
	}
	a, b := make([]byte, 11*512), make([]byte, 33*512)
	a[510] = 0x55
	a[511] = 0xaa
	copy(a[512:], header(1, 15269887, 2))
	copy(a[1024:], entries)
	copy(b, entries)
	copy(b[32*512:], header(15269887, 1, 15269855))
	return a, b
}
func TestPortableModelAcceptsDifferentUnitGUIDsButExactLiveGeometry(t *testing.T) {
	r := modelFixture(t)
	if err := validateBoardRelease(r, "alcatel-pixi7"); err != nil {
		t.Fatal(err)
	}
	var previous boardGPTEvidence
	for _, unit := range []byte{7, 29} {
		a, b := modelGPT(t, r, unit)
		one, err := validateBoardGPT(a, r.Layout.Primary, 1, r, r.Images["diamond"])
		if err != nil {
			t.Fatal(err)
		}
		two, err := validateBoardGPT(b, r.Layout.Backup, 15269887, r, r.Images["diamond"])
		if err != nil {
			t.Fatal(err)
		}
		if one != two {
			t.Fatal("pair disagreement")
		}
		if unit == 29 && one.DiskGUID == previous.DiskGUID {
			t.Fatal("unit identity was not changed")
		}
		previous = one
	}
}
func TestPortableModelRejectsWrongUnselectedPartitionEvenWithValidCRCs(t *testing.T) {
	r := modelFixture(t)
	a, _ := modelGPT(t, r, 7)
	binary.LittleEndian.PutUint64(a[1024+40:1024+48], binary.LittleEndian.Uint64(a[1024+40:1024+48])+1)
	binary.LittleEndian.PutUint32(a[512+88:512+92], crc32.ChecksumIEEE(a[1024:1024+36*128]))
	clear(a[512+16 : 512+20])
	binary.LittleEndian.PutUint32(a[512+16:512+20], crc32.ChecksumIEEE(a[512:512+92]))
	if _, err := validateBoardGPT(a, r.Layout.Primary, 1, r, r.Images["diamond"]); err == nil {
		t.Fatal("accepted changed unselected partition")
	}
}
func TestPortableModelRejectsCaptureBindingsAndModelDrift(t *testing.T) {
	for _, kind := range []string{"guid", "hash", "geometry", "identity", "image"} {
		r := modelFixture(t)
		switch kind {
		case "guid":
			r.Layout.DiskGUID = "unit"
		case "hash":
			r.Layout.Primary.SHA256 = strings.Repeat("a", 64)
		case "geometry":
			r.Layout.Partitions[0].Count++
		case "identity":
			r.Layout.Identity.SoCID++
		case "image":
			v := r.Images["diamond"]
			v.StartSector++
			r.Images["diamond"] = v
		}
		if validateBoardDeviceModel(r) == nil {
			t.Fatal(kind)
		}
	}
}

type modelGateSession struct {
	a, b          []byte
	writes, reads int
}

func (s *modelGateSession) Read(_ context.Context, _ uint32, start, count, sector uint64, out io.Writer) error {
	s.reads++
	var data []byte
	switch start {
	case 0:
		data = s.a
	case 15269855:
		data = s.b
	default:
		data = make([]byte, count*sector)
	}
	_, err := out.Write(data)
	return err
}
func (s *modelGateSession) Execute(context.Context, *qdl.Plan) error { s.writes++; return nil }
func (s *modelGateSession) Reset(context.Context) error              { return nil }
func TestPortableModelWrongBootloaderNeverRequestsAnImageWrite(t *testing.T) {
	r := modelFixture(t)
	a, b := modelGPT(t, r, 8)
	session := &modelGateSession{a: a, b: b}
	p := &boardFlashPlan{release: r, selected: r.Images["diamond"]}
	var out bytes.Buffer
	err := verifyAndWriteBoardQualcomm(context.Background(), p, session, &out)
	if err == nil || !strings.Contains(err.Error(), "bootloader revision") || session.writes != 0 || session.reads != 3 {
		t.Fatal(err, session.writes, session.reads)
	}
}
