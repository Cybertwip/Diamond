// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package main

import (
	"bytes"
	"encoding/binary"
	"errors"
	"fmt"
	"hash/crc32"
	"io"
	"io/fs"
	"regexp"
	"sort"
	"strconv"
	"strings"
)

type bootlogBlock interface {
	io.ReaderAt
	io.Closer
}
type bootlogOpen func(name string, major, minor uint64) (bootlogBlock, error)
type bootlogPartition struct {
	Name, Parent                           string
	Major, Minor, ParentMajor, ParentMinor uint64
}

var bootlogMMCPartition = regexp.MustCompile(`^(mmcblk[0-9]+)p([0-9]+)$`)

func bootlogUEVent(files fs.FS, name string) (map[string]string, error) {
	data, err := readAttribute(files, "sys/class/block/"+name+"/uevent")
	if err != nil {
		return nil, err
	}
	result := map[string]string{}
	for _, line := range strings.Split(strings.TrimSpace(string(data)), "\n") {
		key, value, ok := strings.Cut(line, "=")
		if !ok || key == "" {
			return nil, errors.New("malformed block uevent")
		}
		if _, exists := result[key]; exists {
			return nil, errors.New("duplicate block uevent key")
		}
		result[key] = value
	}
	return result, nil
}

func bootlogNumber(value string) (uint64, error) {
	if value == "" || strings.IndexFunc(value, func(r rune) bool { return r < '0' || r > '9' }) >= 0 {
		return 0, errors.New("expected unsigned decimal sysfs value")
	}
	return strconv.ParseUint(value, 10, 64)
}
func bootlogAttributeNumber(files fs.FS, name string) (uint64, error) {
	data, err := readAttribute(files, name)
	if err != nil {
		return 0, err
	}
	return bootlogNumber(strings.TrimSpace(string(data)))
}
func bootlogDeviceNumbers(files fs.FS, name string, event map[string]string) (uint64, uint64, error) {
	major, err := bootlogNumber(event["MAJOR"])
	if err != nil {
		return 0, 0, err
	}
	minor, err := bootlogNumber(event["MINOR"])
	if err != nil {
		return 0, 0, err
	}
	if major > 0xfff || minor > 0xfffff {
		return 0, 0, errors.New("block device number is out of range")
	}
	data, err := readAttribute(files, "sys/class/block/"+name+"/dev")
	if err != nil {
		return 0, 0, err
	}
	if strings.TrimSpace(string(data)) != fmt.Sprintf("%d:%d", major, minor) {
		return 0, 0, errors.New("block device major/minor metadata disagrees")
	}
	return major, minor, nil
}

func findBootlogPartition(files fs.FS, p bootlogProfile) (bootlogPartition, error) {
	var result bootlogPartition
	directory, err := files.Open("sys/class/block")
	if err != nil {
		return result, err
	}
	defer directory.Close()
	dir, ok := directory.(fs.ReadDirFile)
	if !ok {
		return result, errors.New("sysfs block directory cannot be listed")
	}
	entries, err := dir.ReadDir(257)
	if err != nil && !errors.Is(err, io.EOF) {
		return result, err
	}
	if len(entries) > 256 {
		return result, errors.New("sysfs block listing exceeds its fixed bound")
	}
	count := 0
	for _, entry := range entries {
		match := bootlogMMCPartition.FindStringSubmatch(entry.Name())
		if len(match) != 3 {
			continue
		}
		event, err := bootlogUEVent(files, entry.Name())
		if err != nil {
			return result, err
		}
		if event["PARTNAME"] != "boot" {
			continue
		}
		count++
		if count > 1 {
			return result, errors.New("BOOT partition is not unique among eMMC devices")
		}
		name, parent := entry.Name(), match[1]
		if event["DEVNAME"] != name || event["DEVTYPE"] != "partition" {
			return result, errors.New("BOOT sysfs device name/type disagrees")
		}
		partn, err := bootlogNumber(match[2])
		if err != nil {
			return result, err
		}
		partnEvent, err := bootlogNumber(event["PARTN"])
		if err != nil {
			return result, err
		}
		partnAttr, err := bootlogAttributeNumber(files, "sys/class/block/"+name+"/partition")
		if err != nil {
			return result, err
		}
		if partn != p.PartitionNumber || partnEvent != partn || partnAttr != partn {
			return result, errors.New("BOOT partition number differs from validated profile")
		}
		start, err := bootlogAttributeNumber(files, "sys/class/block/"+name+"/start")
		if err != nil {
			return result, err
		}
		size, err := bootlogAttributeNumber(files, "sys/class/block/"+name+"/size")
		if err != nil {
			return result, err
		}
		if start != p.PartitionStart || size != p.PartitionSectors {
			return result, errors.New("BOOT start/size differs from validated profile")
		}
		if id, ok := event["PARTUUID"]; ok && id != p.PartitionUUID {
			return result, errors.New("BOOT sysfs PARTUUID conflicts with validated profile")
		}
		major, minor, err := bootlogDeviceNumbers(files, name, event)
		if err != nil {
			return result, err
		}
		parentEvent, err := bootlogUEVent(files, parent)
		if err != nil {
			return result, err
		}
		if parentEvent["DEVNAME"] != parent || parentEvent["DEVTYPE"] != "disk" {
			return result, errors.New("BOOT parent is not the named eMMC disk")
		}
		parentSize, err := bootlogAttributeNumber(files, "sys/class/block/"+parent+"/size")
		if err != nil {
			return result, err
		}
		if parentSize != p.DiskSectors {
			return result, errors.New("eMMC capacity differs from validated profile")
		}
		kind, err := readAttribute(files, "sys/class/block/"+parent+"/device/type")
		if err != nil {
			return result, err
		}
		if strings.TrimSpace(string(kind)) != "MMC" {
			return result, errors.New("BOOT parent is not internal MMC storage")
		}
		parentMajor, parentMinor, err := bootlogDeviceNumbers(files, parent, parentEvent)
		if err != nil {
			return result, err
		}
		result = bootlogPartition{Name: name, Parent: parent, Major: major, Minor: minor, ParentMajor: parentMajor, ParentMinor: parentMinor}
	}
	if count != 1 {
		return result, errors.New("no unique BOOT partition matches the validated profile")
	}
	return result, nil
}

func bootlogGUIDString(b []byte) string {
	return fmt.Sprintf("%08x-%04x-%04x-%x-%x", binary.LittleEndian.Uint32(b[:4]), binary.LittleEndian.Uint16(b[4:6]), binary.LittleEndian.Uint16(b[6:8]), b[8:10], b[10:16])
}
func verifyBootlogGPT(data []byte, p bootlogProfile) error {
	if uint64(len(data)) != p.GPTBytes || bootlogSHA(data) != p.GPTHash {
		return errors.New("primary-GPT prefix differs from the validated capture")
	}
	if len(data) < 1536 || !bytes.Equal(data[510:512], []byte{0x55, 0xaa}) {
		return errors.New("primary GPT lacks a protective MBR")
	}
	protective := false
	for i := 0; i < 4; i++ {
		if data[446+i*16+4] == 0xee {
			protective = true
		}
	}
	if !protective {
		return errors.New("primary GPT lacks a protective partition")
	}
	h := data[512:1024]
	if string(h[:8]) != "EFI PART" || binary.LittleEndian.Uint32(h[8:12]) != 0x10000 {
		return errors.New("unsupported GPT header")
	}
	hsize := binary.LittleEndian.Uint32(h[12:16])
	if hsize < 92 || hsize > 512 || binary.LittleEndian.Uint32(h[20:24]) != 0 {
		return errors.New("invalid GPT header fields")
	}
	header := append([]byte{}, h[:hsize]...)
	clear(header[16:20])
	if crc32.ChecksumIEEE(header) != binary.LittleEndian.Uint32(h[16:20]) {
		return errors.New("GPT header CRC mismatch")
	}
	first, last := binary.LittleEndian.Uint64(h[40:48]), binary.LittleEndian.Uint64(h[48:56])
	if binary.LittleEndian.Uint64(h[24:32]) != 1 || binary.LittleEndian.Uint64(h[32:40]) != p.DiskSectors-1 ||
		first < 2 || first > last || last >= p.DiskSectors-1 || bootlogGUIDString(h[56:72]) != p.DiskGUID {
		return errors.New("GPT disk identity/geometry mismatch")
	}
	entryLBA := binary.LittleEndian.Uint64(h[72:80])
	count := uint64(binary.LittleEndian.Uint32(h[80:84]))
	size := uint64(binary.LittleEndian.Uint32(h[84:88]))
	if entryLBA < 2 || entryLBA > p.GPTBytes/512 || count < 1 || count > 512 || size < 128 || size > 4096 || size%128 != 0 || p.PartitionNumber > count {
		return errors.New("invalid bounded GPT array geometry")
	}
	end := entryLBA*512 + count*size
	if end > uint64(len(data)) || (end+511)/512 > first {
		return errors.New("GPT array exceeds the validated prefix")
	}
	array := data[entryLBA*512 : end]
	if crc32.ChecksumIEEE(array) != binary.LittleEndian.Uint32(h[88:92]) {
		return errors.New("GPT partition-array CRC mismatch")
	}
	type extent struct{ first, last uint64 }
	var extents []extent
	seen := map[string]bool{}
	matched := 0
	for i := uint64(0); i < count; i++ {
		entry := array[i*size : (i+1)*size]
		if bytes.Equal(entry[:16], make([]byte, 16)) {
			continue
		}
		id := bootlogGUIDString(entry[16:32])
		if id == "00000000-0000-0000-0000-000000000000" || seen[id] {
			return errors.New("GPT has empty or duplicate partition UUIDs")
		}
		seen[id] = true
		begin, finish := binary.LittleEndian.Uint64(entry[32:40]), binary.LittleEndian.Uint64(entry[40:48])
		if begin < first || begin > finish || finish > last {
			return errors.New("GPT partition lies outside usable storage")
		}
		extents = append(extents, extent{begin, finish})
		wantName := make([]byte, 72)
		copy(wantName, []byte{'b', 0, 'o', 0, 'o', 0, 't', 0})
		isBoot := bytes.Equal(entry[56:128], wantName)
		if isBoot || id == p.PartitionUUID || i+1 == p.PartitionNumber {
			if !isBoot || id != p.PartitionUUID || i+1 != p.PartitionNumber || begin != p.PartitionStart || finish-begin+1 != p.PartitionSectors {
				return errors.New("GPT BOOT UUID/name/start/size disagree")
			}
			matched++
		}
	}
	sort.Slice(extents, func(i, j int) bool { return extents[i].first < extents[j].first })
	for i := 1; i < len(extents); i++ {
		if extents[i-1].last >= extents[i].first {
			return errors.New("GPT partitions overlap")
		}
	}
	if matched != 1 {
		return errors.New("GPT BOOT identity is not unique")
	}
	return nil
}

func readBootlogExact(file bootlogBlock, size int, offset int64) ([]byte, error) {
	data := make([]byte, size)
	n, err := file.ReadAt(data, offset)
	if n != size && err == nil {
		err = io.ErrUnexpectedEOF
	}
	if err != nil || n != size {
		return nil, fmt.Errorf("incomplete bounded BOOT diagnostic read: %d/%d bytes: %w", n, size, err)
	}
	return data, nil
}

// collectBootlog has only three permitted device regions: the already bound
// primary GPT prefix, BOOT's legacy header, and BOOT's fixed last 2 MiB.
// No write/erase/mount method or caller-selected path/offset is exposed.
func collectBootlog(files fs.FS, open bootlogOpen, p bootlogProfile) (bootlogDecoded, error) {
	var empty bootlogDecoded
	if err := p.validate(); err != nil {
		return empty, err
	}
	if _, err := identifyMSM8916(files); err != nil {
		return empty, fmt.Errorf("Alcatel identity unavailable: %w", err)
	}
	selected, err := findBootlogPartition(files, p)
	if err != nil {
		return empty, err
	}
	if open == nil {
		return empty, errors.New("read-only block access is unavailable in this build")
	}
	disk, err := open(selected.Parent, selected.ParentMajor, selected.ParentMinor)
	if err != nil {
		return empty, err
	}
	prefix, readErr := readBootlogExact(disk, int(p.GPTBytes), 0)
	closeErr := disk.Close()
	if readErr != nil {
		return empty, readErr
	}
	if closeErr != nil {
		return empty, closeErr
	}
	if err = verifyBootlogGPT(prefix, p); err != nil {
		return empty, err
	}
	check, err := findBootlogPartition(files, p)
	if err != nil {
		return empty, err
	}
	if check != selected {
		return empty, errors.New("BOOT identity changed before the bounded console read")
	}
	part, err := open(selected.Name, selected.Major, selected.Minor)
	if err != nil {
		return empty, err
	}
	defer part.Close()
	header, err := readBootlogExact(part, bootlogHeaderBytes, 0)
	if err != nil {
		return empty, err
	}
	zone, err := readBootlogExact(part, bootlogTailBytes, bootlogTailOffset)
	if err != nil {
		return empty, err
	}
	// This detects observed concurrent header changes. It does not turn the
	// checksum-less pstore format into an atomic or authenticated snapshot.
	zoneAgain, err := readBootlogExact(part, bootlogZoneHeaderBytes, bootlogTailOffset)
	if err != nil {
		return empty, err
	}
	headerAgain, err := readBootlogExact(part, bootlogHeaderBytes, 0)
	if err != nil {
		return empty, err
	}
	if !bytes.Equal(zone[:bootlogZoneHeaderBytes], zoneAgain) || !bytes.Equal(header, headerAgain) {
		return empty, errors.New("BOOT header or console cursor changed during the read; snapshot not decoded")
	}
	check, err = findBootlogPartition(files, p)
	if err != nil {
		return empty, err
	}
	if check != selected {
		return empty, errors.New("BOOT identity changed during the bounded console read")
	}
	return decodeBootlog(header, zone), nil
}

const diamondStatusUsage = `Usage: diamond-status
       diamond-status --help

Print current procfs/sysfs status, public service summaries and the saved
Alcatel kernel console. Service credentials and modem NV files are not read.
The saved console is read only from the fixed tail of the uniquely verified
BOOT partition using /etc/diamond-bootlog.json. No storage is written,
mounted, erased, or reset. No device path or raw offset option is accepted.
Use diamond-target edl separately to request the known kernel's EDL restart.
`

func printDiamondStatus(output io.Writer, deps dependencies) error {
	if _, err := io.WriteString(output, "Current status snapshot\n"); err != nil {
		return err
	}
	if err := printStatus(output, deps.files); err != nil {
		return err
	}
	if err := printRuntimeStatus(output, deps.files); err != nil {
		return err
	}
	if _, err := io.WriteString(output, "\nSaved eMMC kernel console (fixed BOOT tail, read-only)\n"); err != nil {
		return err
	}
	p, err := readBootlogProfile(deps.files)
	if err != nil {
		_, writeErr := fmt.Fprintf(output, "  unavailable: %s\n", strconv.QuoteToASCII(err.Error()))
		return writeErr
	}
	r, err := collectBootlog(deps.files, deps.readBlock, p)
	if err != nil {
		_, writeErr := fmt.Fprintf(output, "  unavailable: %s\n", strconv.QuoteToASCII(err.Error()))
		return writeErr
	}
	if _, err = fmt.Fprintf(output, "  status: %s; image role: %s; integrity: %s\n  installed image ID: %q\n  saved activation ID: %q\n  freshness: %s\n", r.Status, p.ImageRole, r.Integrity, r.ImageID, r.ActivationID, r.Freshness); err != nil {
		return err
	}
	if r.Reason != "" {
		if _, err = fmt.Fprintf(output, "  reason: %s\n", strconv.QuoteToASCII(r.Reason)); err != nil {
			return err
		}
	}
	if r.HeaderReason != "" {
		if _, err = fmt.Fprintf(output, "  installed header: %s\n", strconv.QuoteToASCII(r.HeaderReason)); err != nil {
			return err
		}
	}
	if _, err = io.WriteString(output, "  No checksum protects this format; valid structure cannot exclude torn data.\n  A matching image ID is not proof of the current boot attempt.\n  Missing logs do not prove that Linux never ran.\n"); err != nil {
		return err
	}
	if r.Status == "decoded" {
		_, err = fmt.Fprintf(output, "--- Saved console; controls/non-ASCII bytes escaped ---\n%s\n--- End saved console ---\n", r.Text)
	}
	return err
}
