// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package main

import (
	"bytes"
	"crypto/sha256"
	"encoding/binary"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"io/fs"
	"regexp"
	"strings"
)

const (
	bootlogConfigPath      = "etc/diamond-bootlog.json"
	bootlogHeaderBytes     = 2048
	bootlogPartitionBytes  = 33554432
	bootlogTailOffset      = 31457280
	bootlogTailBytes       = 2097152
	bootlogZoneHeaderBytes = 12
	bootlogSignature       = 0x43474246
	bootlogMaxGPTBytes     = 65536
)

var (
	bootlogGUID      = regexp.MustCompile(`^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$`)
	bootlogHash      = regexp.MustCompile(`^[0-9a-f]{64}$`)
	bootlogIDPattern = regexp.MustCompile(`^[0-9a-f]{32}$`)
	bootlogMarker    = regexp.MustCompile(`^(?:<[0-9]{1,3}>)?(?:\[ *[0-9]+\.[0-9]+\] *)?(?:diamond_bootlog: )?DIAMOND_BOOTLOG_ACTIVE id=([0-9a-f]{32})$`)
)

// This JSON is generated from the validated original capture. Its format
// constants are also declared in ../bootlog_profile.json and checked in tests.
type bootlogProfile struct {
	Schema           string `json:"schema"`
	Board            string `json:"board"`
	Format           string `json:"format"`
	SectorSize       uint64 `json:"sector_size"`
	PartitionName    string `json:"partition_name"`
	PartitionNumber  uint64 `json:"partition_number"`
	PartitionStart   uint64 `json:"partition_start_sector"`
	PartitionSectors uint64 `json:"partition_num_sectors"`
	PartitionBytes   uint64 `json:"partition_size_bytes"`
	PartitionUUID    string `json:"partition_uuid"`
	DiskGUID         string `json:"disk_guid"`
	DiskSectors      uint64 `json:"disk_num_sectors"`
	GPTBytes         uint64 `json:"gpt_prefix_bytes"`
	GPTHash          string `json:"gpt_prefix_sha256"`
	TailOffset       uint64 `json:"tail_offset_bytes"`
	TailBytes        uint64 `json:"tail_size_bytes"`
	ZoneHeaderBytes  uint64 `json:"zone_header_bytes"`
	ZoneSignature    uint64 `json:"zone_signature"`
	ActivationMarker string `json:"activation_marker"`
	IDParameter      string `json:"boot_id_parameter"`
	ImageRole        string `json:"image_role"`
}

func (p *bootlogProfile) validate() error {
	if p.Schema != "diamond.alcatel.emmc-bootlog.v1" || p.Board != "alcatel-pixi7" ||
		p.Format != "linux-pstore-zone-console-le32" || p.SectorSize != 512 || p.PartitionName != "boot" ||
		p.PartitionSectors != 65536 || p.PartitionBytes != bootlogPartitionBytes ||
		p.TailOffset != bootlogTailOffset || p.TailBytes != bootlogTailBytes ||
		p.ZoneHeaderBytes != bootlogZoneHeaderBytes || p.ZoneSignature != bootlogSignature ||
		p.ActivationMarker != "DIAMOND_BOOTLOG_ACTIVE id=" || p.IDParameter != "diamond.bootlog_id" {
		return errors.New("boot-log configuration differs from the fixed Alcatel format")
	}
	if p.PartitionNumber == 0 || p.PartitionNumber > 512 ||
		p.GPTBytes < 1536 || p.GPTBytes > bootlogMaxGPTBytes || p.GPTBytes%512 != 0 ||
		p.PartitionStart < p.GPTBytes/512 || p.PartitionStart >= 1<<32 ||
		p.DiskSectors >= 1<<32 || p.PartitionStart+p.PartitionSectors >= p.DiskSectors {
		return errors.New("boot-log partition/GPT geometry is outside its fixed bounds")
	}
	for _, value := range []string{p.PartitionUUID, p.DiskGUID} {
		if !bootlogGUID.MatchString(value) || value == "00000000-0000-0000-0000-000000000000" {
			return errors.New("boot-log configuration has an invalid or empty GUID")
		}
	}
	if !bootlogHash.MatchString(p.GPTHash) {
		return errors.New("boot-log configuration lacks a primary-GPT SHA-256")
	}
	if p.ImageRole == "" {
		p.ImageRole = "diamond"
	}
	if p.ImageRole != "diamond" && p.ImageRole != "recovery" {
		return errors.New("boot-log image_role must be diamond or recovery")
	}
	return nil
}

func readBootlogProfile(files fs.FS) (bootlogProfile, error) {
	var profile bootlogProfile
	file, err := files.Open(bootlogConfigPath)
	if err != nil {
		return profile, err
	}
	defer file.Close()
	info, err := file.Stat()
	if err != nil {
		return profile, err
	}
	if !info.Mode().IsRegular() {
		return profile, errors.New("boot-log configuration is not a regular file")
	}
	data, err := io.ReadAll(io.LimitReader(file, 16385))
	if err != nil {
		return profile, err
	}
	if len(data) > 16384 {
		return profile, errors.New("boot-log configuration exceeds 16 KiB")
	}
	// Reject duplicate keys as well as unknown keys; last-key-wins parsing can
	// hide an altered geometry in an otherwise plausible configuration.
	d := json.NewDecoder(bytes.NewReader(data))
	token, err := d.Token()
	if err != nil || token != json.Delim('{') {
		return profile, errors.New("boot-log configuration is not a JSON object")
	}
	values := map[string]json.RawMessage{}
	for d.More() {
		token, err = d.Token()
		if err != nil {
			return profile, err
		}
		name, ok := token.(string)
		if !ok {
			return profile, errors.New("invalid boot-log configuration key")
		}
		if _, exists := values[name]; exists {
			return profile, errors.New("duplicate boot-log configuration key")
		}
		var value json.RawMessage
		if err = d.Decode(&value); err != nil {
			return profile, err
		}
		if bytes.Equal(bytes.TrimSpace(value), []byte("null")) || (name == "image_role" && bytes.Equal(bytes.TrimSpace(value), []byte(`""`))) {
			return profile, errors.New("null or empty boot-log configuration field")
		}
		values[name] = value
	}
	if _, err = d.Token(); err != nil {
		return profile, err
	}
	var extra any
	if err = d.Decode(&extra); err != io.EOF {
		return profile, errors.New("trailing boot-log configuration data")
	}
	canonical, err := json.Marshal(values)
	if err != nil {
		return profile, err
	}
	d = json.NewDecoder(bytes.NewReader(canonical))
	d.DisallowUnknownFields()
	if err = d.Decode(&profile); err != nil {
		return profile, err
	}
	return profile, profile.validate()
}

func bootlogImageID(header []byte) (string, error) {
	if len(header) < bootlogHeaderBytes || string(header[:8]) != "ANDROID!" {
		return "", errors.New("missing complete legacy Android boot header")
	}
	u32 := func(offset int) uint64 { return uint64(binary.LittleEndian.Uint32(header[offset : offset+4])) }
	kernel, ramdisk, second, page, dt := u32(8), u32(16), u32(24), u32(36), u32(40)
	if (page != 2048 && page != 4096 && page != 8192 && page != 16384) || u32(44) != 0 ||
		second != 0 || kernel == 0 || ramdisk == 0 || u32(12) == 0 || u32(20) == 0 || u32(32) == 0 || (dt >= 1 && dt <= 4) {
		return "", errors.New("unsupported legacy Android boot header")
	}
	align := func(size uint64) uint64 { return (size + page - 1) / page * page }
	if page+align(kernel)+align(ramdisk)+align(dt) > bootlogTailOffset {
		return "", errors.New("Android boot payload overlaps the reserved console tail")
	}
	cstring := func(data []byte) []byte {
		if i := bytes.IndexByte(data, 0); i >= 0 {
			return data[:i]
		}
		return data
	}
	command := append(append([]byte{}, cstring(header[64:576])...), cstring(header[608:1632])...)
	for _, value := range command {
		if value < 32 || value >= 127 {
			return "", errors.New("boot command line is not printable ASCII")
		}
	}
	ids, err := kernelBootlogIDs(string(command))
	if err != nil {
		return "", err
	}
	if len(ids) == 0 {
		return "", nil
	}
	if len(ids) != 1 {
		return "", errors.New("boot-log ID is duplicated or malformed")
	}
	value := ids[0]
	if !bootlogIDPattern.MatchString(value) || value == strings.Repeat("0", 32) {
		return "", errors.New("boot-log ID must be one nonzero lowercase 32-hex token")
	}
	return value, nil
}

func kernelBootlogIDs(command string) ([]string, error) {
	var result []string
	for position := 0; position < len(command); {
		for position < len(command) && command[position] == ' ' {
			position++
		}
		begin, quoted := position, false
		for position < len(command) {
			char := command[position]
			if char == '"' {
				quoted = !quoted
			}
			if char == ' ' && !quoted {
				break
			}
			position++
		}
		if quoted {
			return nil, errors.New("boot command line contains an unclosed double quote")
		}
		token := command[begin:position]
		if token == "" {
			break
		}
		if strings.HasPrefix(token, `"`) && strings.HasSuffix(token, `"`) {
			token = token[1 : len(token)-1]
		}
		name, value, equals := strings.Cut(token, "=")
		if !equals && name == "--" {
			break
		}
		if equals && strings.HasPrefix(value, `"`) && strings.HasSuffix(value, `"`) {
			value = value[1 : len(value)-1]
		}
		if strings.ReplaceAll(name, "-", "_") == "diamond.bootlog_id" {
			result = append(result, value)
		}
	}
	return result, nil
}

type bootlogDecoded struct {
	Status, Reason, HeaderReason, ImageID, ActivationID, Freshness, Integrity, Text string
	Length, Start, MarkerCount, MalformedMarkers                                    int
	Wrapped                                                                         bool
}

func safeBootlogText(data []byte) string {
	var out strings.Builder
	for _, value := range data {
		switch {
		case value == '\n':
			out.WriteByte('\n')
		case value == '\\':
			out.WriteString(`\\`)
		case value >= 32 && value <= 126:
			out.WriteByte(value)
		default:
			fmt.Fprintf(&out, `\x%02x`, value)
		}
	}
	return out.String()
}

func decodeBootlog(header, zone []byte) bootlogDecoded {
	r := bootlogDecoded{Status: "unavailable", Freshness: "unknown", Integrity: "not-validated"}
	id, err := bootlogImageID(header)
	if err != nil {
		r.HeaderReason = err.Error()
	} else {
		r.ImageID = id
	}
	if len(zone) != bootlogTailBytes {
		r.Status = "invalid"
		r.Reason = "truncated or oversized fixed console zone"
		r.Integrity = "invalid-or-torn"
		return r
	}
	sig := binary.LittleEndian.Uint32(zone[:4])
	r.Length = int(int32(binary.LittleEndian.Uint32(zone[4:8])))
	r.Start = int(int32(binary.LittleEndian.Uint32(zone[8:12])))
	capacity := bootlogTailBytes - bootlogZoneHeaderBytes
	if sig != bootlogSignature {
		r.Reason = "no supported console signature"
		r.Integrity = "unavailable"
		return r
	}
	if r.Length < 0 || r.Length > capacity || r.Start < 0 || r.Start > capacity || (r.Length < capacity && r.Start != r.Length) {
		r.Status = "invalid"
		r.Reason = "inconsistent console length/cursor; possibly torn or another layout"
		r.Integrity = "invalid-or-torn"
		return r
	}
	r.Integrity = "structure-only-no-checksum"
	if r.Length == 0 {
		r.Status = "empty"
		r.Reason = "console header is valid but contains no saved bytes"
		return r
	}
	data := zone[bootlogZoneHeaderBytes:]
	var payload []byte
	if r.Length < capacity {
		payload = data[:r.Length]
	} else {
		r.Wrapped = true
		payload = append(append(make([]byte, 0, capacity), data[r.Start:]...), data[:r.Start]...)
	}
	var markerID string
	for _, line := range bytes.Split(payload, []byte{'\n'}) {
		if !bytes.Contains(line, []byte("DIAMOND_BOOTLOG_ACTIVE")) {
			continue
		}
		match := bootlogMarker.FindSubmatch(line)
		if len(match) == 2 && string(match[1]) != strings.Repeat("0", 32) {
			r.MarkerCount++
			markerID = string(match[1])
		} else {
			r.MalformedMarkers++
		}
	}
	r.Status = "decoded"
	r.Text = safeBootlogText(payload)
	switch {
	case r.MarkerCount == 1 && r.MalformedMarkers == 0:
		r.ActivationID = markerID
		switch {
		case r.ImageID == "":
			r.Freshness = "saved-image-unbound"
		case r.ImageID == markerID:
			r.Freshness = "matching-image-unknown-boot-attempt"
		default:
			r.Freshness = "different-image-stale-for-installed-image"
		}
	case r.MarkerCount > 0 || r.MalformedMarkers > 0:
		r.Freshness = "ambiguous-activation-markers"
	default:
		r.Freshness = "unknown-no-activation-marker"
	}
	return r
}

func bootlogSHA(data []byte) string {
	value := sha256.Sum256(data)
	return hex.EncodeToString(value[:])
}
