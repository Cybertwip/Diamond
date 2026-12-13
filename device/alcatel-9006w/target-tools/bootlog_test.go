// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package main

import (
	"bytes"
	"encoding/binary"
	"encoding/json"
	"errors"
	"fmt"
	"hash/crc32"
	"io"
	"os"
	"reflect"
	"strings"
	"testing"
	"testing/fstest"
)

const bootlogTestID = "0123456789abcdef0123456789abcdef"
const bootlogOtherID = "fedcba9876543210fedcba9876543210"

func testBootlogHeader(command string) []byte {
	data := make([]byte, 2048)
	copy(data, []byte("ANDROID!"))
	values := []uint32{64, 0x80008000, 64, 0x81000000, 0, 0, 0x80000100, 2048, 0, 0}
	for i, value := range values {
		binary.LittleEndian.PutUint32(data[8+i*4:], value)
	}
	copy(data[64:576], command)
	return data
}
func testBootlogMarker(id string) []byte {
	return []byte("[    2.125000] diamond_bootlog: DIAMOND_BOOTLOG_ACTIVE id=" + id + "\n")
}
func testBootlogZone(payload []byte, start int) []byte {
	data := make([]byte, bootlogTailBytes)
	binary.LittleEndian.PutUint32(data, bootlogSignature)
	binary.LittleEndian.PutUint32(data[4:], uint32(len(payload)))
	if start < 0 {
		start = len(payload)
	}
	binary.LittleEndian.PutUint32(data[8:], uint32(start))
	copy(data[12:], payload)
	return data
}

func testBootlogProfileAndGPT() (bootlogProfile, []byte) {
	p := bootlogProfile{Schema: "diamond.alcatel.emmc-bootlog.v1", Board: "alcatel-pixi7", Format: "linux-pstore-zone-console-le32",
		SectorSize: 512, PartitionName: "boot", PartitionNumber: 1, PartitionStart: 128, PartitionSectors: 65536, PartitionBytes: bootlogPartitionBytes,
		DiskSectors: 70000, GPTBytes: 1536, TailOffset: bootlogTailOffset, TailBytes: bootlogTailBytes, ZoneHeaderBytes: 12, ZoneSignature: bootlogSignature,
		ActivationMarker: "DIAMOND_BOOTLOG_ACTIVE id=", IDParameter: "diamond.bootlog_id", ImageRole: "recovery"}
	diskGUID, partGUID := make([]byte, 16), make([]byte, 16)
	diskGUID[0], partGUID[0] = 2, 3
	p.DiskGUID, p.PartitionUUID = bootlogGUIDString(diskGUID), bootlogGUIDString(partGUID)
	data := make([]byte, 1536)
	data[450] = 0xee
	data[510], data[511] = 0x55, 0xaa
	h := data[512:1024]
	copy(h, []byte("EFI PART"))
	binary.LittleEndian.PutUint32(h[8:], 0x10000)
	binary.LittleEndian.PutUint32(h[12:], 92)
	binary.LittleEndian.PutUint64(h[24:], 1)
	binary.LittleEndian.PutUint64(h[32:], p.DiskSectors-1)
	binary.LittleEndian.PutUint64(h[40:], 128)
	binary.LittleEndian.PutUint64(h[48:], p.DiskSectors-3)
	copy(h[56:], diskGUID)
	binary.LittleEndian.PutUint64(h[72:], 2)
	binary.LittleEndian.PutUint32(h[80:], 4)
	binary.LittleEndian.PutUint32(h[84:], 128)
	entry := data[1024:1152]
	entry[0] = 1
	copy(entry[16:], partGUID)
	binary.LittleEndian.PutUint64(entry[32:], p.PartitionStart)
	binary.LittleEndian.PutUint64(entry[40:], p.PartitionStart+p.PartitionSectors-1)
	copy(entry[56:], []byte{'b', 0, 'o', 0, 'o', 0, 't', 0})
	binary.LittleEndian.PutUint32(h[88:], crc32.ChecksumIEEE(data[1024:]))
	binary.LittleEndian.PutUint32(h[16:], crc32.ChecksumIEEE(h[:92]))
	p.GPTHash = bootlogSHA(data)
	return p, data
}

func testBootlogFS(p bootlogProfile) fstest.MapFS {
	config, _ := json.Marshal(p)
	f := fstest.MapFS{}
	put := func(path, data string) { f[path] = &fstest.MapFile{Data: []byte(data)} }
	f[bootlogConfigPath] = &fstest.MapFile{Data: config}
	put("sys/devices/soc0/soc_id", "206\n")
	put("proc/cpuinfo", "Hardware : Qualcomm Technologies, Inc MSM8916\n")
	put("sys/class/block/mmcblk0/uevent", "MAJOR=179\nMINOR=0\nDEVNAME=mmcblk0\nDEVTYPE=disk\n")
	put("sys/class/block/mmcblk0/dev", "179:0\n")
	put("sys/class/block/mmcblk0/size", fmt.Sprint(p.DiskSectors)+"\n")
	put("sys/class/block/mmcblk0/device/type", "MMC\n")
	// The known old kernel exposes PARTNAME/PARTN, not PARTUUID. The latter
	// is verified from the bounded primary GPT before the BOOT device opens.
	put("sys/class/block/mmcblk0p1/uevent", "MAJOR=179\nMINOR=1\nDEVNAME=mmcblk0p1\nDEVTYPE=partition\nPARTN=1\nPARTNAME=boot\n")
	put("sys/class/block/mmcblk0p1/dev", "179:1\n")
	put("sys/class/block/mmcblk0p1/partition", "1\n")
	put("sys/class/block/mmcblk0p1/start", fmt.Sprint(p.PartitionStart)+"\n")
	put("sys/class/block/mmcblk0p1/size", fmt.Sprint(p.PartitionSectors)+"\n")
	return f
}

func TestBootlogProfileMatchesSharedFormatAndRejectsUnsafeConfig(t *testing.T) {
	p, _ := testBootlogProfileAndGPT()
	data, err := os.ReadFile("../bootlog_profile.json")
	if err != nil {
		t.Fatal(err)
	}
	var shared, actual map[string]any
	if err = json.Unmarshal(data, &shared); err != nil {
		t.Fatal(err)
	}
	encoded, _ := json.Marshal(p)
	json.Unmarshal(encoded, &actual)
	for key, want := range shared {
		if !reflect.DeepEqual(actual[key], want) {
			t.Fatalf("shared profile mismatch %s: %v / %v", key, actual[key], want)
		}
	}
	valid, err := readBootlogProfile(testBootlogFS(p))
	if err != nil || valid != p {
		t.Fatalf("valid profile: %+v %v", valid, err)
	}
	for _, change := range []struct {
		name    string
		replace func(string) string
	}{
		{"unknown key", func(s string) string { return strings.Replace(s, "{", `{"raw_path":"/dev/mmcblk0",`, 1) }},
		{"duplicate key", func(s string) string {
			return strings.Replace(s, "{", `{"schema":"diamond.alcatel.emmc-bootlog.v1",`, 1)
		}},
		{"tail moved", func(s string) string {
			return strings.Replace(s, `"tail_offset_bytes":31457280`, `"tail_offset_bytes":0`, 1)
		}},
		{"bad geometry", func(s string) string {
			return strings.Replace(s, `"partition_start_sector":128`, `"partition_start_sector":true`, 1)
		}},
		{"trailing data", func(s string) string { return s + "{}" }},
		{"null role", func(s string) string { return strings.Replace(s, `"image_role":"recovery"`, `"image_role":null`, 1) }},
	} {
		t.Run(change.name, func(t *testing.T) {
			files := testBootlogFS(p)
			files[bootlogConfigPath].Data = []byte(change.replace(string(encoded)))
			if _, err := readBootlogProfile(files); err == nil {
				t.Fatal("unsafe config accepted")
			}
		})
	}
}

func TestBootlogCommandLineQuotesAndBoundary(t *testing.T) {
	for _, tc := range []struct {
		command, want string
		bad           bool
	}{
		{"console=tty0 diamond.bootlog_id=" + bootlogTestID, bootlogTestID, false},
		{"diamond.bootlog-id=" + bootlogTestID, bootlogTestID, false},
		{`diamond.bootlog_id="` + bootlogTestID + `"`, bootlogTestID, false},
		{`"diamond.bootlog_id=` + bootlogTestID + `"`, bootlogTestID, false},
		{"-- diamond.bootlog_id=" + bootlogTestID, "", false},
		{"diamond.bootlog_id=" + bootlogTestID + " -- diamond.bootlog_id=" + bootlogOtherID, bootlogTestID, false},
		{`other="diamond.bootlog_id=` + bootlogTestID + `"`, "", false},
		{"diamond.bootlog_id=" + bootlogTestID + " diamond.bootlog_id=" + bootlogTestID, "", true},
		{"diamond.bootlog_id=" + bootlogTestID + " diamond.bootlog-id=" + bootlogTestID, "", true},
		{"diamond.bootlog_id=" + strings.Repeat("0", 32), "", true},
		{"diamond.bootlog_id=" + strings.ToUpper(bootlogTestID), "", true},
		{`diamond.bootlog_id="` + bootlogTestID, "", true},
		{"diamond.bootlog_id", "", true},
	} {
		t.Run(tc.command, func(t *testing.T) {
			id, err := bootlogImageID(testBootlogHeader(tc.command))
			if (err != nil) != tc.bad || id != tc.want {
				t.Fatalf("id=%q err=%v", id, err)
			}
		})
	}
}

func TestBootlogDecodeFreshnessWrapAndControls(t *testing.T) {
	header := testBootlogHeader("diamond.bootlog_id=" + bootlogTestID)
	for _, tc := range []struct {
		name            string
		header, payload []byte
		freshness       string
	}{
		{"same-image", header, testBootlogMarker(bootlogTestID), "matching-image-unknown-boot-attempt"},
		{"different-image", header, testBootlogMarker(bootlogOtherID), "different-image-stale-for-installed-image"},
		{"recovery", testBootlogHeader("console=tty0"), testBootlogMarker(bootlogOtherID), "saved-image-unbound"},
		{"no-marker", header, []byte("Kernel command line: diamond.bootlog_id=" + bootlogTestID + "\n"), "unknown-no-activation-marker"},
		{"duplicate", header, append(testBootlogMarker(bootlogTestID), testBootlogMarker(bootlogTestID)...), "ambiguous-activation-markers"},
	} {
		t.Run(tc.name, func(t *testing.T) {
			r := decodeBootlog(tc.header, testBootlogZone(tc.payload, -1))
			if r.Status != "decoded" || r.Freshness != tc.freshness || r.Integrity != "structure-only-no-checksum" {
				t.Fatalf("bad decode %+v", r)
			}
		})
	}
	capacity := bootlogTailBytes - 12
	chronological := append(testBootlogMarker(bootlogTestID), bytes.Repeat([]byte{'x'}, capacity-len(testBootlogMarker(bootlogTestID))-1)...)
	chronological = append(chronological, '\n')
	for _, start := range []int{0, 123, capacity} {
		stored := append(append([]byte{}, chronological[capacity-start:]...), chronological[:capacity-start]...)
		r := decodeBootlog(header, testBootlogZone(stored, start))
		if r.Text != string(chronological) || !r.Wrapped || r.ActivationID != bootlogTestID {
			t.Fatalf("wrap=%d status=%s freshness=%s", start, r.Status, r.Freshness)
		}
	}
	text := safeBootlogText([]byte("ok\x1b[31m\r\t\x00\x7f\xff\\\n"))
	if text != "ok\\x1b[31m\\x0d\\x09\\x00\\x7f\\xff\\\\\n" {
		t.Fatalf("unsafe text %q", text)
	}
}

func TestBootlogRejectsInvalidAndTornShapes(t *testing.T) {
	header := testBootlogHeader("diamond.bootlog_id=" + bootlogTestID)
	for _, pair := range [][2]int{{-1, 0}, {0, -1}, {bootlogTailBytes, 0}, {3, 2}, {0, 1}, {bootlogTailBytes - 12, bootlogTailBytes}} {
		zone := testBootlogZone(nil, 0)
		binary.LittleEndian.PutUint32(zone[4:], uint32(pair[0]))
		binary.LittleEndian.PutUint32(zone[8:], uint32(pair[1]))
		r := decodeBootlog(header, zone)
		if r.Status != "invalid" || r.Text != "" {
			t.Fatalf("invalid cursor accepted %v", pair)
		}
	}
	for _, tc := range []struct {
		zone   []byte
		status string
	}{{testBootlogZone(nil, 0), "empty"}, {make([]byte, bootlogTailBytes), "unavailable"}, {make([]byte, 100), "invalid"}, {make([]byte, bootlogTailBytes+1), "invalid"}} {
		r := decodeBootlog(header, tc.zone)
		if r.Status != tc.status || r.Text != "" {
			t.Fatalf("status %s / %s", r.Status, tc.status)
		}
	}
}

type bootlogReadRecord struct {
	name   string
	offset int64
	bytes  int
}
type bootlogFakeBlock struct {
	name     string
	regions  map[int64][]byte
	reads    *[]bootlogReadRecord
	closed   *int
	changing bool
	short    bool
}

func (f *bootlogFakeBlock) ReadAt(data []byte, offset int64) (int, error) {
	*f.reads = append(*f.reads, bootlogReadRecord{f.name, offset, len(data)})
	region, ok := f.regions[offset]
	if !ok {
		return 0, errors.New("unexpected raw read")
	}
	n := copy(data, region)
	if f.changing && offset == bootlogTailOffset && len(data) == 12 {
		data[8] ^= 1
	}
	if f.short && n > 0 {
		n--
	}
	if n < len(data) {
		return n, io.EOF
	}
	return n, nil
}
func (f *bootlogFakeBlock) Close() error { *f.closed++; return nil }

func bootlogFakeOpener(t *testing.T, prefix, header, zone []byte, reads *[]bootlogReadRecord, opened *[]string, closed *int, changing bool) bootlogOpen {
	return func(name string, major, minor uint64) (bootlogBlock, error) {
		*opened = append(*opened, name)
		if major != 179 {
			t.Fatalf("unexpected major %d", major)
		}
		switch name {
		case "mmcblk0":
			if minor != 0 {
				t.Fatal("disk minor")
			}
			return &bootlogFakeBlock{name: name, regions: map[int64][]byte{0: prefix}, reads: reads, closed: closed}, nil
		case "mmcblk0p1":
			if minor != 1 {
				t.Fatal("part minor")
			}
			return &bootlogFakeBlock{name: name, regions: map[int64][]byte{0: header, bootlogTailOffset: zone}, reads: reads, closed: closed, changing: changing}, nil
		}
		return nil, fmt.Errorf("unexpected device %q", name)
	}
}

func TestBootlogStockSysfsReadsOnlyVerifiedFixedRegions(t *testing.T) {
	p, prefix := testBootlogProfileAndGPT()
	files := testBootlogFS(p)
	var reads []bootlogReadRecord
	var opened []string
	closed := 0
	open := bootlogFakeOpener(t, prefix, testBootlogHeader(""), testBootlogZone(testBootlogMarker(bootlogOtherID), -1), &reads, &opened, &closed, false)
	r, err := collectBootlog(files, open, p)
	if err != nil || r.Freshness != "saved-image-unbound" || r.ActivationID != bootlogOtherID {
		t.Fatalf("collect: %+v %v", r, err)
	}
	if !reflect.DeepEqual(opened, []string{"mmcblk0", "mmcblk0p1"}) || closed != 2 {
		t.Fatalf("opens=%v closes=%d", opened, closed)
	}
	want := []bootlogReadRecord{{"mmcblk0", 0, 1536}, {"mmcblk0p1", 0, 2048}, {"mmcblk0p1", bootlogTailOffset, bootlogTailBytes}, {"mmcblk0p1", bootlogTailOffset, 12}, {"mmcblk0p1", 0, 2048}}
	if !reflect.DeepEqual(reads, want) {
		t.Fatalf("unexpected ranges %+v", reads)
	}
}

func TestBootlogExtendedMajorPartition23ReadsVerifiedConsole(t *testing.T) {
	// Linux uses the extended block major for partition 23 when the eMMC
	// disk has only eight consecutive minors. The disk remains major 179;
	// the partition's allocated minor is independent of its GPT number.
	p, original := testBootlogProfileAndGPT()
	p.PartitionNumber, p.PartitionStart, p.DiskSectors = 23, 400480, 15269888
	p.GPTBytes, p.ImageRole = 4096, "diamond"
	prefix := make([]byte, p.GPTBytes)
	copy(prefix[:1024], original[:1024])
	entry := prefix[1024+22*128 : 1024+23*128]
	copy(entry, original[1024:1152])
	binary.LittleEndian.PutUint64(entry[32:], p.PartitionStart)
	binary.LittleEndian.PutUint64(entry[40:], p.PartitionStart+p.PartitionSectors-1)
	h := prefix[512:1024]
	binary.LittleEndian.PutUint64(h[32:], p.DiskSectors-1)
	binary.LittleEndian.PutUint64(h[48:], p.DiskSectors-34)
	binary.LittleEndian.PutUint32(h[80:], 24)
	binary.LittleEndian.PutUint32(h[88:], crc32.ChecksumIEEE(prefix[1024:]))
	clear(h[16:20])
	binary.LittleEndian.PutUint32(h[16:], crc32.ChecksumIEEE(h[:92]))
	p.GPTHash = bootlogSHA(prefix)
	files := testBootlogFS(p)
	for name, file := range files {
		if strings.HasPrefix(name, "sys/class/block/mmcblk0p1/") {
			files[strings.Replace(name, "mmcblk0p1/", "mmcblk0p23/", 1)] = file
			delete(files, name)
		}
	}
	files["sys/class/block/mmcblk0p23/uevent"].Data = []byte("MAJOR=259\nMINOR=17\nDEVNAME=mmcblk0p23\nDEVTYPE=partition\nPARTN=23\nPARTNAME=boot\n")
	files["sys/class/block/mmcblk0p23/dev"].Data = []byte("259:17\n")
	files["sys/class/block/mmcblk0p23/partition"].Data = []byte("23\n")
	header := testBootlogHeader("diamond.bootlog_id=" + bootlogTestID)
	zone := testBootlogZone(testBootlogMarker(bootlogTestID), -1)
	var reads []bootlogReadRecord
	var opened []string
	closed := 0
	open := func(name string, major, minor uint64) (bootlogBlock, error) {
		opened = append(opened, name)
		switch name {
		case "mmcblk0":
			if major != 179 || minor != 0 {
				t.Fatalf("wrong parent device %d:%d", major, minor)
			}
			return &bootlogFakeBlock{name: name, regions: map[int64][]byte{0: prefix}, reads: &reads, closed: &closed}, nil
		case "mmcblk0p23":
			if major != 259 || minor != 17 {
				t.Fatalf("partition device number was inferred instead of read from sysfs: %d:%d", major, minor)
			}
			return &bootlogFakeBlock{name: name, regions: map[int64][]byte{0: header, bootlogTailOffset: zone}, reads: &reads, closed: &closed}, nil
		}
		return nil, fmt.Errorf("unexpected device %q", name)
	}
	r, err := collectBootlog(files, open, p)
	if err != nil || r.Status != "decoded" || r.Freshness != "matching-image-unknown-boot-attempt" || r.ActivationID != bootlogTestID {
		t.Fatalf("extended-major BOOT collect: %+v %v", r, err)
	}
	if !reflect.DeepEqual(opened, []string{"mmcblk0", "mmcblk0p23"}) || closed != 2 {
		t.Fatalf("opens=%v closes=%d", opened, closed)
	}
	want := []bootlogReadRecord{{"mmcblk0", 0, 4096}, {"mmcblk0p23", 0, 2048}, {"mmcblk0p23", bootlogTailOffset, bootlogTailBytes}, {"mmcblk0p23", bootlogTailOffset, 12}, {"mmcblk0p23", 0, 2048}}
	if !reflect.DeepEqual(reads, want) {
		t.Fatalf("unexpected ranges %+v", reads)
	}
}

func TestBootlogSysfsMismatchNeverOpensStorage(t *testing.T) {
	p, _ := testBootlogProfileAndGPT()
	for _, tc := range []struct{ name, path, data string }{
		{"wrong-start", "sys/class/block/mmcblk0p1/start", "129"},
		{"wrong-size", "sys/class/block/mmcblk0p1/size", "65535"},
		{"external-SD", "sys/class/block/mmcblk0/device/type", "SD"},
		{"wrong-capacity", "sys/class/block/mmcblk0/size", "70001"},
		{"wrong-SoC", "sys/devices/soc0/soc_id", "207"},
		{"wrong-device-node", "sys/class/block/mmcblk0p1/dev", "1:1"},
	} {
		t.Run(tc.name, func(t *testing.T) {
			files := testBootlogFS(p)
			files[tc.path] = &fstest.MapFile{Data: []byte(tc.data)}
			_, err := collectBootlog(files, func(string, uint64, uint64) (bootlogBlock, error) {
				t.Fatal("opened storage despite mismatch")
				return nil, nil
			}, p)
			if err == nil {
				t.Fatal("mismatch accepted")
			}
		})
	}
	files := testBootlogFS(p)
	files["sys/class/block/mmcblk1p1/uevent"] = &fstest.MapFile{Data: []byte("PARTNAME=boot\n")}
	_, err := collectBootlog(files, func(string, uint64, uint64) (bootlogBlock, error) { t.Fatal("ambiguous BOOT opened"); return nil, nil }, p)
	if err == nil || !strings.Contains(err.Error(), "not unique") {
		t.Fatalf("ambiguous result %v", err)
	}
}

func TestBootlogCorruptGPTStopsBeforePartitionAndChangingCursorFails(t *testing.T) {
	p, prefix := testBootlogProfileAndGPT()
	for _, rehash := range []bool{false, true} {
		damaged := append([]byte{}, prefix...)
		damaged[1040] ^= 1
		profile := p
		if rehash {
			profile.GPTHash = bootlogSHA(damaged)
		}
		var reads []bootlogReadRecord
		var opened []string
		closed := 0
		open := bootlogFakeOpener(t, damaged, nil, nil, &reads, &opened, &closed, false)
		_, err := collectBootlog(testBootlogFS(profile), open, profile)
		if err == nil || len(opened) != 1 || opened[0] != "mmcblk0" || closed != 1 {
			t.Fatalf("GPT failure did not stop: %v %v", err, opened)
		}
		if rehash && !strings.Contains(err.Error(), "CRC") {
			t.Fatalf("CRC mismatch hidden %v", err)
		}
	}
	var reads []bootlogReadRecord
	var opened []string
	closed := 0
	open := bootlogFakeOpener(t, prefix, testBootlogHeader(""), testBootlogZone(testBootlogMarker(bootlogTestID), -1), &reads, &opened, &closed, true)
	r, err := collectBootlog(testBootlogFS(p), open, p)
	if err == nil || !strings.Contains(err.Error(), "changed during") || r.Text != "" {
		t.Fatalf("changing console decoded %+v %v", r, err)
	}
}

func TestDiamondStatusAliasIsReadOnlyAndLegacyRoutingRetained(t *testing.T) {
	for _, args := range [][]string{{"--help"}, {"edl"}, {"--device", "mmcblk0"}, {"status"}} {
		files := &observedFS{FS: fstest.MapFS{}}
		var out bytes.Buffer
		err := runEntrypoint("/sbin/diamond-status", args, &out, dependencies{files: files, rebootSupported: true})
		if (err == nil) != (len(args) == 1 && args[0] == "--help") || len(files.opened) != 0 {
			t.Fatalf("alias routing %v: %v, opens=%v", args, err, files.opened)
		}
	}
	p, prefix := testBootlogProfileAndGPT()
	var reads []bootlogReadRecord
	var opened []string
	closed := 0
	open := bootlogFakeOpener(t, prefix, testBootlogHeader(""), testBootlogZone(testBootlogMarker(bootlogOtherID), -1), &reads, &opened, &closed, false)
	var out bytes.Buffer
	if err := runEntrypoint("diamond-status", nil, &out, dependencies{files: testBootlogFS(p), readBlock: open}); err != nil {
		t.Fatal(err)
	}
	for _, want := range []string{"Current status snapshot", "Saved eMMC kernel console", "saved-image-unbound", bootlogOtherID, "No checksum", "not proof of the current boot attempt"} {
		if !strings.Contains(out.String(), want) {
			t.Fatalf("output missing %q", want)
		}
	}
	if closed != 2 {
		t.Fatalf("unclosed devices %d", closed)
	}
	out.Reset()
	if err := runEntrypoint("diamond-target", nil, &out, dependencies{}); err != nil || !strings.Contains(out.String(), "Usage: diamond-target status") {
		t.Fatalf("legacy help changed %v", err)
	}
}
