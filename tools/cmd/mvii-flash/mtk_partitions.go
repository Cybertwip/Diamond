package main

import (
	"bytes"
	"encoding/binary"
	"fmt"
	"io"
	"path/filepath"
	"strconv"
	"strings"
	"unicode/utf16"
)

const j36UltraObservedUserBytes = uint64(0xe9000000)

type mtkLivePartition struct {
	Name   string
	Offset uint64
	Size   uint64
	Source string
}

type mbrPartitionEntry struct {
	Index    int
	Type     byte
	Offset   uint64
	Size     uint64
	Extended bool
}

func readPartitionsMTKFeed(cfg config) error {
	feedCfg := cfg
	if strings.TrimSpace(feedCfg.mtkFeedPayload) == "" {
		feedCfg.mtkFeedPayload = "auto"
	}
	payload, err := loadMTKFeedPayload(feedCfg)
	if err != nil {
		return err
	}

	fmt.Printf("Using MTK feed payload for live partition read: %s (%s, 0x%x bytes)\n",
		payload.Path, payload.Kind, len(payload.Data))
	fmt.Printf("Loading payload to 0x%x, entry 0x%x\n", payload.LoadAddr, payload.EntryAddr)
	fmt.Println("Reading live eMMC USER partition metadata; no flash writes will be performed.")

	client, err := connectMTKSerialForFeedReadOnly(feedCfg.device)
	if err != nil {
		return err
	}
	defer func() {
		_ = client.port.Close()
	}()
	hello := client.feedPayloadHello
	if client.feedPayloadReady {
		fmt.Println("Reusing existing MVIIFlash payload; no reset or payload upload needed.")
	} else {
		if err := client.disableMT6592Watchdog(); err != nil {
			fmt.Printf("Warning: could not disable MT6592 watchdog before feed payload boot: %v\n", err)
		}
		if err := client.sendDA(payload.LoadAddr, 0, payload.Data); err != nil {
			return fmt.Errorf("send feed payload to 0x%x: %w", payload.LoadAddr, err)
		}
		if err := client.jumpDA(payload.EntryAddr); err != nil {
			fmt.Printf("JUMP_DA reported %v - waiting for the feed payload protocol anyway.\n", err)
		}

		hello, err = client.waitMTKFeedHello()
		if err != nil {
			return err
		}
	}
	if hello.Name != "" {
		fmt.Printf("Feed payload ready: %s\n", hello.Name)
	} else {
		fmt.Println("Feed payload ready.")
	}
	stopInterruptReset := installMTKFeedInterruptReset(client)
	defer stopInterruptReset()

	parts, seq, err := client.readMTKFeedLivePartitions(1)
	if err != nil {
		return err
	}

	printMTKLivePartitions(parts)
	if sparts := tryLoadScatterPartitions(cfg); len(sparts) > 0 {
		fmt.Println("Additional reference scatter entries (unverified):")
		for _, sp := range sparts {
			fmt.Printf("  %-20s offset=0x%08x size=0x%08x (%s)\n", sp.Name, sp.Offset, sp.Size, sp.Source)
		}
	}
	boot, ok := findMTKLivePartition(parts, "BOOTIMG")
	if !ok {
		boot, ok = findMTKLivePartition(parts, "BOOT")
	}
	if !ok {
		boot = mtkLivePartition{Name: "BOOTIMG reference", Offset: j36UltraScatterBootImageOffset}
	}
	data, _, err := client.readMTKFeedBytes(seq, boot.Offset, mtkSerialBlockSize, mtkLegacyEMMCPartUser, "BOOTIMG header")
	if err != nil {
		return err
	}
	printMTKFeedImageHeaderProbe(boot.Name, boot.Offset, data)
	fmt.Println("A readable boot header does not verify the complete image or its bootability.")
	fmt.Println("Leaving MVIIFlash payload running for more read-only probes (use -reuse on next read for speed). Power-cycle the board to return to BROM if needed.")
	return nil
}

func (c *mtkSerialClient) readMTKFeedLivePartitions(seq uint32) ([]mtkLivePartition, uint32, error) {
	const tailRead = uint32(0x10000)

	// Read a conservative head area (small enough to avoid geometry errors on some
	// payload/BROM handoffs and PIO modes). 0x4000 is enough for MBR + GPT header.
	const headRead = uint32(0x4000)
	head, nextSeq, err := c.readMTKFeedBytes(seq, 0, headRead, mtkLegacyEMMCPartUser, "eMMC USER head (MBR/GPT/PMT search)")
	if err != nil {
		// Some payloads (especially right after BROM reset into "USER PIO") reject
		// reads at LBA 0 with "geometry is invalid" even for small lengths.
		// This is not fatal for partition discovery — we fall back to the
		// well-known scatter offsets for UBOOT/BOOTIMG which is what you
		// actually need for flashing on this target.
		if strings.Contains(err.Error(), "geometry is invalid") ||
			strings.Contains(err.Error(), "READ offset/length") {
			fmt.Printf("Warning: payload rejected read at offset 0 (%v). Using scatter fallbacks for known UBOOT/BOOTIMG locations.\n", err)
			head = nil
			seq = nextSeq
		} else {
			return nil, nextSeq, err
		}
	} else {
		seq = nextSeq
	}

	// Search the head we actually got (may be nil or tiny on geometry errors).
	if len(head) > 0 {
		if parts := parseMTKPMTPartitions(head, 0, j36UltraObservedUserBytes); len(parts) != 0 {
			fmt.Println("Live PMT detected in head area.")
			return parts, seq, nil
		}
	}

	// Try GPT from whatever we have.
	var gptParts []mtkLivePartition
	if len(head) > 0 {
		gptParts = parseGPTPartitions(head)
	}
	if len(gptParts) == 0 && len(head) >= 1024 && bytes.Equal(head[512:512+8], []byte("EFI PART")) {
		// Try to fetch entries separately (targeted read, not at 0).
		hdr := head[512:1024]
		partLba := binary.LittleEndian.Uint64(hdr[72:80])
		numParts := binary.LittleEndian.Uint32(hdr[80:84])
		partEntrySz := binary.LittleEndian.Uint32(hdr[84:88])
		if partEntrySz == 128 && numParts > 0 && partLba > 0 {
			entriesLen := numParts * 128
			if entriesLen > 0x8000 {
				entriesLen = 0x8000
			}
			entriesOff := partLba * 512
			entriesData, n2, rerr := c.readMTKFeedBytes(seq, entriesOff, entriesLen, mtkLegacyEMMCPartUser, "GPT partition entries")
			seq = n2
			if rerr == nil {
				fake := make([]byte, 1024+len(entriesData))
				copy(fake[512:1024], hdr)
				copy(fake[1024:], entriesData)
				gptParts = parseGPTPartitions(fake)
			}
		}
	}
	if len(gptParts) != 0 {
		fmt.Println("GPT partition table detected.")
		return gptParts, seq, nil
	}

	// Check the observed capacity first, then only the documented legacy
	// metadata locations. A capacity probe is never a substitute for a table.
	fmt.Println("Checking eMMC USER capacity. The boundary probe expects an out-of-range read.")
	actualSize, next, err := c.discoverEMMCUserSize(seq)
	seq = next
	if err != nil {
		return nil, seq, err
	}
	fmt.Printf("Detected eMMC USER capacity: 0x%x bytes.\n", actualSize)

	for _, offset := range []uint64{
		actualSize - 0x100000, // legacy PMT location used by the reference tools
		actualSize - 0xf0000,  // adjacent 64 KiB mirror candidate
		actualSize - 0x20000,
		actualSize - 0x10000,
	} {
		if offset >= actualSize || actualSize-offset < uint64(tailRead) {
			continue
		}
		fmt.Printf("Checking PMT at 0x%x.\n", offset)
		data, next, err := c.readMTKFeedBytes(seq, offset, tailRead, mtkLegacyEMMCPartUser, "PMT")
		seq = next
		if err != nil {
			return nil, seq, err
		}
		if offset == actualSize-0x100000 && hasJ36PMT1(data) {
			parts, err := parseJ36PMT11(data, offset, actualSize)
			if err != nil {
				return nil, seq, fmt.Errorf("invalid J36 PMTv1 at 0x%x: %w", offset, err)
			}
			fmt.Printf("Live PMT 1.1 and mirror agree at 0x%x and 0x%x.\n", offset, offset+j36PMTBlock)
			return parts, seq, nil
		}
		if parts := parseMTKPMTPartitions(data, offset, actualSize); len(parts) != 0 {
			fmt.Printf("Live PMT detected at 0x%x.\n", offset)
			return parts, seq, nil
		}
	}

	parts, seq := c.readMBRLikePartitions(seq, head, 0, actualSize)
	if len(parts) == 0 && actualSize > 0x380200 {
		const legacyMBR = uint64(0x380000)
		fmt.Printf("Checking legacy MediaTek MBR at 0x%x.\n", legacyMBR)
		data, next, err := c.readMTKFeedBytes(seq, legacyMBR, mtkSerialBlockSize, mtkLegacyEMMCPartUser, "legacy MBR")
		seq = next
		if err != nil {
			return nil, seq, err
		}
		parts, seq = c.readMBRLikePartitions(seq, data, legacyMBR, actualSize)
	}

	fmt.Println("No supported live named partition table found at the checked locations.")
	fmt.Println("BOOTIMG and UBOOT below are reference offsets; verify them independently before flashing.")
	parts = append(parts,
		mtkLivePartition{Name: "UBOOT", Offset: j36UltraScatterLKOffset, Size: j36UltraScatterLKSize, Source: "scatter-fallback"},
		mtkLivePartition{Name: "BOOTIMG", Offset: j36UltraScatterBootImageOffset, Size: j36UltraScatterBootImageSize, Source: "scatter-fallback"},
	)
	return parts, seq, nil
}

// CMD17 R1 bit 31 is OUT_OF_RANGE. A transport failure or other card error
// cannot establish the capacity of a device.
func isEMMCOutOfRange(err error) bool {
	if err == nil || !strings.Contains(err.Error(), "eMMC block read failed") {
		return false
	}
	_, response, ok := strings.Cut(err.Error(), "resp=0x")
	if !ok || len(response) < 8 {
		return false
	}
	value, parseErr := strconv.ParseUint(response[:8], 16, 32)
	return parseErr == nil && value&0x80000000 != 0
}

func (c *mtkSerialClient) discoverEMMCUserSize(seq uint32) (uint64, uint32, error) {
	const block = uint64(mtkSerialBlockSize)
	// The first failing sector is the capacity in sectors. Start near the
	// expected geometry to avoid a long sequence of invalid reads.
	readSector := func(sector uint64) (bool, error) {
		_, next, err := c.readMTKFeedBytes(seq, sector*block, uint32(block), mtkLegacyEMMCPartUser, "size probe")
		seq = next
		if err == nil {
			return true, nil
		}
		if isEMMCOutOfRange(err) {
			return false, nil
		}
		return false, err
	}
	low, high := uint64(0), uint64(0x200000000)/block
	for _, size := range []uint64{j36UltraObservedUserBytes, j36UltraEMMCUserBytes} {
		sector := size / block
		if sector <= low || sector >= high {
			continue
		}
		valid, err := readSector(sector - 1)
		if err != nil {
			return 0, seq, err
		}
		if !valid {
			high = sector - 1
			continue
		}
		low = sector
		valid, err = readSector(sector)
		if err != nil {
			return 0, seq, err
		}
		if !valid {
			return size, seq, nil
		}
		low = sector + 1
	}
	// Search sector indices, so the bounds always advance by at least one.
	for low < high {
		mid := low + (high-low)/2
		valid, err := readSector(mid)
		if err != nil {
			return 0, seq, err
		}
		if valid {
			low = mid + 1
		} else {
			high = mid
		}
	}
	if low == 0 || low == uint64(0x200000000)/block {
		return 0, seq, fmt.Errorf("could not establish eMMC USER capacity within supported 8 GiB range")
	}
	return low * block, seq, nil
}

// readMTKFeedRange keeps each READ within the bundled payload's 64 KiB limit.
func (c *mtkSerialClient) readMTKFeedRange(seq uint32, offset, length uint64, part byte, label string, dst io.Writer) (uint32, error) {
	if length == 0 || offset%mtkSerialBlockSize != 0 || length%mtkSerialBlockSize != 0 || offset+length < offset {
		return seq, fmt.Errorf("invalid eMMC read range 0x%x/0x%x: use nonzero, 512-byte-aligned ranges", offset, length)
	}
	const maxRead = uint64(0x10000)
	for done := uint64(0); done < length; {
		chunk := min(maxRead, length-done)
		data, next, err := c.readMTKFeedBytes(seq, offset+done, uint32(chunk), part, label)
		seq = next
		if err != nil {
			return seq, fmt.Errorf("read %s at 0x%x (0x%x of 0x%x bytes complete): %w", label, offset+done, done, length, err)
		}
		n, err := dst.Write(data)
		if err != nil {
			return seq, err
		}
		if n != len(data) {
			return seq, io.ErrShortWrite
		}
		done += chunk
	}
	return seq, nil
}

func (c *mtkSerialClient) readMTKFeedBytes(seq uint32, offset uint64, length uint32, part byte, label string) ([]byte, uint32, error) {
	read := buildMTKFeedReadPayload(offset, length, uint32(part), mtkSerialBlockSize)
	if err := c.writeMTKFeedFrame(mtkFeedFrameRead, seq, read); err != nil {
		return nil, seq, fmt.Errorf("send feed READ for %s: %w", label, err)
	}
	data, err := c.waitMTKFeedReadDataAt(seq, label, offset, length)
	if err != nil {
		return nil, seq + 1, err
	}
	return data, seq + 1, nil
}

func parseMTKPMTPartitions(data []byte, baseOffset, capacity uint64) []mtkLivePartition {
	var out []mtkLivePartition
	for pos := 0; pos+8+96 <= len(data); pos += mtkSerialBlockSize {
		magic := data[pos : pos+4]
		if !bytes.Equal(magic, []byte("3vTP")) && !bytes.Equal(magic, []byte("PTv3")) &&
			!bytes.Equal(magic, []byte("MPT3")) && !bytes.Equal(magic, []byte("3TPM")) {
			continue
		}
		for entry := pos + 8; entry+96 <= len(data); entry += 96 {
			name := trimNULASCII(data[entry : entry+64])
			if name == "" {
				break
			}
			size := binary.LittleEndian.Uint64(data[entry+64 : entry+72])
			offset := binary.LittleEndian.Uint64(data[entry+80 : entry+88])
			if size == 0 || offset >= capacity || size > capacity-offset || offset%512 != 0 || size%512 != 0 {
				continue
			}
			out = append(out, mtkLivePartition{
				Name:   strings.ToUpper(name),
				Offset: offset,
				Size:   size,
				Source: fmt.Sprintf("PMT@0x%x", baseOffset+uint64(pos)),
			})
		}
		if len(out) != 0 {
			return out
		}
	}
	return nil
}

func (c *mtkSerialClient) readMBRLikePartitions(seq uint32, head []byte, base, capacity uint64) ([]mtkLivePartition, uint32) {
	primary, extended := parseMBRPrimaryPartitions(head, base, capacity)
	out := append([]mtkLivePartition(nil), primary...)
	for _, ext := range extended {
		ebrOffset := ext.Offset
		seen := map[uint64]bool{}
		for chain := 0; chain < 128; chain++ {
			if ebrOffset == 0 || ebrOffset >= capacity || seen[ebrOffset] {
				break
			}
			seen[ebrOffset] = true
			ebr, nextSeq, err := c.readMTKFeedBytes(seq, ebrOffset, mtkSerialBlockSize, mtkLegacyEMMCPartUser,
				fmt.Sprintf("EBR chain at 0x%x", ebrOffset))
			seq = nextSeq
			if err != nil {
				fmt.Printf("Warning: could not read EBR chain at 0x%x: %v\n", ebrOffset, err)
				break
			}
			logical, next := parseEBRPartitions(ebr, ext.Offset, ebrOffset, chain, capacity)
			out = append(out, logical...)
			if next == 0 {
				break
			}
			ebrOffset = next
		}
	}
	return out, seq
}

func parseMBRLikePartitions(data []byte) []mtkLivePartition {
	parts, _ := parseMBRPrimaryPartitions(data, 0, j36UltraEMMCUserBytes)
	return parts
}

func parseMBRPrimaryPartitions(data []byte, base, capacity uint64) ([]mtkLivePartition, []mbrPartitionEntry) {
	if len(data) < 512 || data[510] != 0x55 || data[511] != 0xaa {
		return nil, nil
	}
	var parts []mtkLivePartition
	var extended []mbrPartitionEntry
	for i := 0; i < 4; i++ {
		entry, ok := parseMBRPartitionEntry(data[446+i*16:446+(i+1)*16], i+1, base, capacity)
		if !ok {
			continue
		}
		if entry.Extended {
			extended = append(extended, entry)
			continue
		}
		parts = append(parts, mtkLivePartition{
			Name:   fmt.Sprintf("MBR%d:type%02x", entry.Index, entry.Type),
			Offset: entry.Offset,
			Size:   entry.Size,
			Source: fmt.Sprintf("MBR@0x%x", base),
		})
	}
	return parts, extended
}

func parseEBRPartitions(data []byte, extendedBase uint64, ebrOffset uint64, chain int, capacity uint64) ([]mtkLivePartition, uint64) {
	if len(data) < 512 || data[510] != 0x55 || data[511] != 0xaa {
		return nil, 0
	}
	var out []mtkLivePartition
	var next uint64
	for i := 0; i < 4; i++ {
		base := ebrOffset
		entry, ok := parseMBRPartitionEntry(data[446+i*16:446+(i+1)*16], i+1, base, capacity)
		if !ok {
			continue
		}
		if entry.Extended {
			link, ok := parseMBRPartitionEntry(data[446+i*16:446+(i+1)*16], i+1, extendedBase, capacity)
			if ok && link.Offset != ebrOffset {
				next = link.Offset
			}
			continue
		}
		out = append(out, mtkLivePartition{
			Name:   fmt.Sprintf("EBR%02d-%d:type%02x", chain+1, i+1, entry.Type),
			Offset: entry.Offset,
			Size:   entry.Size,
			Source: fmt.Sprintf("EBR@0x%x", ebrOffset),
		})
	}
	return out, next
}

func parseMBRPartitionEntry(raw []byte, index int, baseOffset, capacity uint64) (mbrPartitionEntry, bool) {
	if len(raw) < 16 {
		return mbrPartitionEntry{}, false
	}
	partType := raw[4]
	firstLBA := binary.LittleEndian.Uint32(raw[8:12])
	sectors := binary.LittleEndian.Uint32(raw[12:16])
	if partType == 0 || sectors == 0 {
		return mbrPartitionEntry{}, false
	}
	offset := baseOffset + uint64(firstLBA)*mtkSerialBlockSize
	size := uint64(sectors) * mtkSerialBlockSize
	if offset >= capacity || size == 0 {
		return mbrPartitionEntry{}, false
	}
	if !mbrPartitionTypeIsExtended(partType) && size > capacity-offset {
		return mbrPartitionEntry{}, false
	}
	return mbrPartitionEntry{
		Index:    index,
		Type:     partType,
		Offset:   offset,
		Size:     size,
		Extended: mbrPartitionTypeIsExtended(partType),
	}, true
}

func mbrPartitionTypeIsExtended(partType byte) bool {
	return partType == 0x05 || partType == 0x0f || partType == 0x85
}

func applyMTKLivePartitionOffsets(plans []mtkFeedWritePlan, parts []mtkLivePartition) {
	for i := range plans {
		name := strings.ToUpper(strings.TrimSpace(plans[i].PartitionName))
		if name == "" {
			continue
		}
		part, ok := findMTKLivePartition(parts, name)
		if !ok && name == "UBOOT" {
			part, ok = findMTKLivePartition(parts, "LK")
		}
		if !ok {
			continue
		}
		if plans[i].PartitionDelta > part.Size || plans[i].TransferLength > part.Size-plans[i].PartitionDelta {
			fmt.Printf("Warning: live %s partition at 0x%x is only 0x%x bytes; keeping planned offset 0x%x for %s delta 0x%x length 0x%x.\n",
				part.Name, part.Offset, part.Size, plans[i].TargetOffset, plans[i].Label, plans[i].PartitionDelta, plans[i].TransferLength)
			continue
		}
		target := part.Offset + plans[i].PartitionDelta
		if plans[i].TargetOffset != target {
			fmt.Printf("Using live %s offset from %s: 0x%x + delta 0x%x instead of scatter fallback 0x%x for %s.\n",
				part.Name, part.Source, part.Offset, plans[i].PartitionDelta, plans[i].TargetOffset, plans[i].Label)
			plans[i].TargetOffset = target
		}
	}
}

func findMTKLivePartition(parts []mtkLivePartition, name string) (mtkLivePartition, bool) {
	name = strings.ToUpper(strings.TrimSpace(name))
	for _, part := range parts {
		if strings.EqualFold(part.Name, name) {
			return part, true
		}
	}
	return mtkLivePartition{}, false
}

func printMTKLivePartitions(parts []mtkLivePartition) {
	if len(parts) == 0 {
		fmt.Println("No live partitions found.")
		return
	}
	fmt.Println("eMMC USER partition map (source shown for each entry; scatter fallbacks are unverified):")
	for _, part := range parts {
		fmt.Printf("  %-20s offset=0x%08x size=0x%08x (%s)\n", part.Name, part.Offset, part.Size, part.Source)
	}
	if uboot, ok := findMTKLivePartition(parts, "UBOOT"); ok {
		fmt.Printf("  preloader UBOOT target: offset=0x%x size=0x%x (%s)\n", uboot.Offset, uboot.Size, uboot.Source)
	}
	if bootimg, ok := findMTKLivePartition(parts, "BOOTIMG"); ok {
		fmt.Printf("  Android BOOTIMG target: offset=0x%x size=0x%x (%s)\n", bootimg.Offset, bootimg.Size, bootimg.Source)
	}
}

func trimNULASCII(raw []byte) string {
	if idx := bytes.IndexByte(raw, 0); idx >= 0 {
		raw = raw[:idx]
	}
	s := strings.TrimSpace(string(raw))
	for _, r := range s {
		if r < 0x20 || r > 0x7e {
			return ""
		}
	}
	return s
}

// tryLoadScatterPartitions loads named partitions from a scatter file in the
// given root (if any) so that -partitions and -part NAME can surface the
// names the user knows (protect_f, protect_s, 2, 3, 4, ...).
func tryLoadScatterPartitions(cfg config) []mtkLivePartition {
	var cands []string
	if cfg.mtkScatter != "" {
		cands = append(cands, cfg.mtkScatter)
	}
	if cfg.root != "" {
		cands = append(cands,
			filepath.Join(cfg.root, "MT6592_Android_scatter.txt"),
			filepath.Join(cfg.root, "scatter.txt"),
			filepath.Join(cfg.root, "MTK_Android_scatter.txt"),
		)
	}
	for _, p := range cands {
		if !fileExists(p) {
			continue
		}
		ents, err := parseMTKScatterFile(p)
		if err != nil {
			continue
		}
		var res []mtkLivePartition
		for _, e := range ents {
			// List every EMMC_USER partition, including non-download ones such as
			// PROTECT_F / PROTECT_S / NVRAM (file_name NONE). They are still real
			// partitions the user wants to see and read.
			reg := strings.ToUpper(strings.TrimSpace(e.Region))
			if reg != "EMMC_USER" {
				continue
			}
			nm := strings.ToUpper(strings.TrimSpace(e.PartitionName))
			if nm == "" {
				continue
			}
			res = append(res, mtkLivePartition{
				Name:   nm,
				Offset: e.LinearStart,
				Size:   e.PartitionSize,
				Source: "scatter",
			})
		}
		if len(res) > 0 {
			return res
		}
	}
	return nil
}

func decodeUTF16LE(b []byte) string {
	if len(b) == 0 {
		return ""
	}
	if len(b)%2 != 0 {
		b = b[:len(b)-1]
	}
	codes := make([]uint16, len(b)/2)
	for i := range codes {
		codes[i] = binary.LittleEndian.Uint16(b[i*2 : i*2+2])
	}
	for i, c := range codes {
		if c == 0 {
			codes = codes[:i]
			break
		}
	}
	return string(utf16.Decode(codes))
}

func parseGPTPartitions(data []byte) []mtkLivePartition {
	if len(data) < 1024 {
		return nil
	}
	// GPT header at LBA 1 (offset 512)
	hdr := data[512:1024]
	if !bytes.Equal(hdr[0:8], []byte("EFI PART")) {
		return nil
	}
	partLba := binary.LittleEndian.Uint64(hdr[72:80])
	numParts := binary.LittleEndian.Uint32(hdr[80:84])
	partEntrySize := binary.LittleEndian.Uint32(hdr[84:88])
	if partEntrySize != 128 {
		return nil
	}
	entriesOff := int(partLba * 512)
	if entriesOff >= len(data) {
		return nil
	}
	maxEntries := (len(data) - entriesOff) / int(partEntrySize)
	if uint32(maxEntries) > numParts {
		maxEntries = int(numParts)
	}
	var out []mtkLivePartition
	for i := 0; i < maxEntries; i++ {
		eoff := entriesOff + i*128
		if eoff+128 > len(data) {
			break
		}
		ent := data[eoff : eoff+128]
		// type GUID all zero => unused
		zero := true
		for j := 0; j < 16; j++ {
			if ent[j] != 0 {
				zero = false
				break
			}
		}
		if zero {
			continue
		}
		startLBA := binary.LittleEndian.Uint64(ent[32:40])
		endLBA := binary.LittleEndian.Uint64(ent[40:48])
		if endLBA < startLBA {
			continue
		}
		sz := (endLBA - startLBA + 1) * 512
		off := startLBA * 512
		name := decodeUTF16LE(ent[56 : 56+72])
		name = strings.ToUpper(strings.TrimSpace(name))
		if name == "" {
			name = fmt.Sprintf("GPT%d", i+1)
		}
		out = append(out, mtkLivePartition{
			Name:   name,
			Offset: off,
			Size:   sz,
			Source: "GPT",
		})
	}
	return out
}
