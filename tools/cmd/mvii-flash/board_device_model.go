// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package main

import (
	"bytes"
	"crypto/sha256"
	"encoding/binary"
	"encoding/hex"
	"errors"
	"fmt"
	"sort"
	"strings"
	"unicode/utf16"
)

type boardModelIdentity struct {
	Compatible []string `json:"compatible"`
	SoCID      uint32   `json:"soc_id"`
}
type boardModelGPT struct {
	Revision       uint32 `json:"revision"`
	HeaderSize     uint32 `json:"header_size"`
	FirstUsable    uint64 `json:"first_usable_lba"`
	LastUsable     uint64 `json:"last_usable_lba"`
	EntryCount     uint32 `json:"entry_count"`
	EntrySize      uint32 `json:"entry_size"`
	PrimaryEntries uint64 `json:"primary_entries_lba"`
	BackupEntries  uint64 `json:"backup_entries_lba"`
}
type boardModelPartition struct {
	Number     uint32 `json:"number"`
	Name       string `json:"name"`
	TypeGUID   string `json:"type_guid"`
	Attributes uint64 `json:"attributes"`
	Start      uint64 `json:"start_sector"`
	Count      uint64 `json:"num_sectors"`
}

// Fingerprint of all 36 reviewed model partition records, in number order.
// Includes names, type GUIDs, attributes and geometry, never per-unit GUIDs.
// The test compares this with device/alcatel-9006w/device.json so the source
// database and host's accepted write geometry cannot silently drift apart.
const alcatelModelGeometrySHA256 = "cb44e20d21ee2976181415824bf44b489b139bd9c419618909689997bd02d931"

func boardModelGeometryHash(parts []boardModelPartition) string {
	sorted := append([]boardModelPartition(nil), parts...)
	sort.Slice(sorted, func(i, j int) bool { return sorted[i].Number < sorted[j].Number })
	h := sha256.New()
	for _, p := range sorted {
		fmt.Fprintf(h, "%d:%s:%s:%d:%d:%d\n", p.Number, p.Name, p.TypeGUID, p.Start, p.Count, p.Attributes)
	}
	return hex.EncodeToString(h.Sum(nil))
}
func validateBoardDeviceModel(r boardRelease) error {
	l := r.Layout
	expected := boardModelGPT{65536, 92, 34, 15269854, 36, 128, 2, 15269855}
	if r.Board != "alcatel-pixi7" || r.Role == "diagnostic" || l.Schema != "diamond.device-layout.v1" || l.Validation != "model-gpt-crc" ||
		l.ModelID != "alcatel-9006w-msm8916-8gb" || !validBoardSHA(l.ProfileSHA) || l.Identity.SoCID != 206 ||
		strings.Join(l.Identity.Compatible, ",") != "alcatel,9006w,qcom,msm8916" || l.SectorSize != 512 || l.PhysicalPartition != 0 ||
		l.DiskSectors != 15269888 || l.DiskGUID != "" || l.GPT != expected || len(l.Partitions) != 36 ||
		l.Primary.StartSector != 0 || l.Primary.NumSectors != 11 || l.Primary.SHA256 != "" ||
		l.Backup.StartSector != 15269855 || l.Backup.NumSectors != 33 || l.Backup.SHA256 != "" ||
		boardModelGeometryHash(l.Partitions) != alcatelModelGeometrySHA256 {
		return errors.New("portable device model differs from reviewed 9006W geometry or contains a unit binding")
	}
	for _, image := range r.Images {
		matches := 0
		for _, p := range l.Partitions {
			if p.Name == image.Partition && p.Start == image.StartSector && p.Count == image.PartitionSectors {
				matches++
			}
		}
		if matches != 1 {
			return errors.New("image partition is not the corresponding reviewed model partition")
		}
	}
	return nil
}
func boardGPTGUID(data []byte) string {
	return fmt.Sprintf("%08x-%04x-%04x-%x-%x", binary.LittleEndian.Uint32(data[:4]), binary.LittleEndian.Uint16(data[4:6]), binary.LittleEndian.Uint16(data[6:8]), data[8:10], data[10:16])
}
func validateLiveBoardModel(header, entries []byte, headerLBA uint64, r boardRelease) error {
	if err := validateBoardDeviceModel(r); err != nil {
		return err
	}
	g := r.Layout.GPT
	lba := g.PrimaryEntries
	if headerLBA != 1 {
		lba = g.BackupEntries
	}
	if binary.LittleEndian.Uint32(header[12:16]) != g.HeaderSize || binary.LittleEndian.Uint32(header[20:24]) != 0 ||
		binary.LittleEndian.Uint64(header[40:48]) != g.FirstUsable || binary.LittleEndian.Uint64(header[48:56]) != g.LastUsable ||
		binary.LittleEndian.Uint64(header[72:80]) != lba || binary.LittleEndian.Uint32(header[80:84]) != g.EntryCount ||
		binary.LittleEndian.Uint32(header[84:88]) != g.EntrySize || len(entries) != int(g.EntryCount*g.EntrySize) {
		return errors.New("live GPT header differs from device model")
	}
	parts := make(map[uint32]boardModelPartition, len(r.Layout.Partitions))
	for _, p := range r.Layout.Partitions {
		parts[p.Number] = p
	}
	unitGUIDs := make(map[string]bool, len(parts))
	for i := uint32(0); i < g.EntryCount; i++ {
		e := entries[i*g.EntrySize : (i+1)*g.EntrySize]
		p, ok := parts[i+1]
		if !ok || bytes.Equal(e[16:32], make([]byte, 16)) {
			return errors.New("live GPT partition identity is missing")
		}
		guid := boardGPTGUID(e[16:32])
		if unitGUIDs[guid] {
			return errors.New("live GPT duplicates a partition GUID")
		}
		unitGUIDs[guid] = true
		words := make([]uint16, 0, 36)
		terminated := false
		for at := 56; at < 128; at += 2 {
			v := binary.LittleEndian.Uint16(e[at : at+2])
			if v == 0 {
				terminated = true
			} else if terminated {
				return errors.New("live GPT name has nonzero trailing data")
			} else {
				words = append(words, v)
			}
		}
		start, end := binary.LittleEndian.Uint64(e[32:40]), binary.LittleEndian.Uint64(e[40:48])
		if string(utf16.Decode(words)) != p.Name || boardGPTGUID(e[:16]) != p.TypeGUID ||
			binary.LittleEndian.Uint64(e[48:56]) != p.Attributes || start != p.Start || end < start || end-start+1 != p.Count {
			return errors.New("live GPT partition differs from device model")
		}
	}
	return nil
}
