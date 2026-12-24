package main

import (
	"bytes"
	"encoding/binary"
	"fmt"
	"strings"
)

// The MT6592 J36 PMTv1.1 pair is in the first 8 KiB of the final MiB of
// eMMC USER. Unlike the 1.0 format, its 96-byte records include a region ID.
// PRELOADER and MBR both start at zero, in different hardware regions.
const j36PMTBlock = 4096

func hasJ36PMT1(data []byte) bool {
	return bytes.HasPrefix(data, []byte("1vTP")) || bytes.HasPrefix(data, []byte("PTv1")) ||
		(len(data) >= j36PMTBlock+4 && string(data[j36PMTBlock:j36PMTBlock+4]) == "1TPM")
}

func parseJ36PMT11(data []byte, base, capacity uint64) ([]mtkLivePartition, error) {
	const (
		entrySize = 96
		end       = j36PMTBlock - 8 // update metadata followed by a copy of the magic
	)
	if capacity < 0x100000 || base != capacity-0x100000 || len(data) < 2*j36PMTBlock {
		return nil, fmt.Errorf("missing primary/mirror pair at end of USER")
	}
	primary, mirror := data[:j36PMTBlock], data[j36PMTBlock:2*j36PMTBlock]
	for i, page := range [][]byte{primary, mirror} {
		magic := []string{"1vTP", "1TPM"}[i]
		if string(page[:4]) != magic || string(page[end+4:]) != magic {
			return nil, fmt.Errorf("invalid %s signature or trailer", magic)
		}
		if string(page[4:8]) != "1.1\x00" {
			return nil, fmt.Errorf("unsupported %s version %q", magic, page[4:8])
		}
	}
	// The sequence byte agrees. Per-copy update flags (including byte
	// 0xffa) legitimately differ. Never merge or select conflicting maps.
	if primary[end] != mirror[end] || !bytes.Equal(primary[8:end], mirror[8:end]) {
		return nil, fmt.Errorf("primary and mirror entries or sequences disagree")
	}

	source := fmt.Sprintf("PMT@0x%x", base)
	seen := make(map[string]bool)
	var parts []mtkLivePartition
	var lastEnd uint64
	for pos := 8; pos+entrySize <= end; pos += entrySize {
		row := primary[pos : pos+entrySize]
		if row[0] == 0 {
			if len(bytes.Trim(primary[pos:end], "\x00")) != 0 {
				return nil, fmt.Errorf("nonempty data after partition list")
			}
			break
		}
		n := bytes.IndexByte(row[:64], 0)
		if n <= 0 || len(bytes.Trim(row[n:64], "\x00")) != 0 {
			return nil, fmt.Errorf("invalid name at record offset 0x%x", pos)
		}
		name := strings.ToUpper(string(row[:n]))
		for _, c := range row[:n] {
			if !(c >= 'a' && c <= 'z' || c >= 'A' && c <= 'Z' || c >= '0' && c <= '9' || c == '_') {
				return nil, fmt.Errorf("invalid partition name at record offset 0x%x", pos)
			}
		}
		if seen[name] {
			return nil, fmt.Errorf("duplicate partition %s", name)
		}
		seen[name] = true
		size := binary.LittleEndian.Uint64(row[64:72])
		region := binary.LittleEndian.Uint64(row[72:80])
		offset := binary.LittleEndian.Uint64(row[80:88])
		// The 4 GB J36 can omit the size on this terminal, end-relative
		// marker. Always keep the full reserved tail out of the USER map.
		if name == "BMTPOOL" {
			validSize := size == j36ReservedTail || (size == 0 && capacity == j36UltraObservedUserBytes)
			if region != mtkLegacyEMMCPartUser || offset != 0xffff00a8 || !validSize {
				return nil, fmt.Errorf("invalid BMTPOOL marker (region 0x%x, offset 0x%x, size 0x%x)", region, offset, size)
			}
			if capacity < j36ReservedTail || lastEnd > capacity-j36ReservedTail {
				return nil, fmt.Errorf("USER partitions end at 0x%x inside the reserved BMTPOOL tail", lastEnd)
			}
			if len(bytes.Trim(primary[pos+entrySize:end], "\x00")) != 0 {
				return nil, fmt.Errorf("nonempty data after BMTPOOL marker")
			}
			break
		}
		if size == 0 || size%mtkSerialBlockSize != 0 {
			return nil, fmt.Errorf("invalid %s size 0x%x", name, size)
		}
		if name == "PRELOADER" && region == mtkLegacyEMMCPartBoot1 && offset == 0 {
			continue
		}
		if region != mtkLegacyEMMCPartUser || name == "PRELOADER" {
			return nil, fmt.Errorf("unexpected eMMC region 0x%x for %s", region, name)
		}
		if offset%mtkSerialBlockSize != 0 || offset < lastEnd || offset >= base || size > base-offset {
			return nil, fmt.Errorf("overlapping or invalid USER bounds for %s", name)
		}
		parts = append(parts, mtkLivePartition{Name: name, Offset: offset, Size: size, Source: source})
		lastEnd = offset + size
	}
	if len(parts) == 0 {
		return nil, fmt.Errorf("no USER partitions")
	}
	return parts, nil
}
