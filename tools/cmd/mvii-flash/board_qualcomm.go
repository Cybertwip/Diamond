// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package main

import (
	"bytes"
	"context"
	"crypto/sha256"
	"encoding/binary"
	"encoding/hex"
	"errors"
	"fmt"
	"hash/crc32"
	"io"
	"os"
	"powerengine/deployment/internal/qdl"
	"strings"
	"time"
	"unicode/utf16"
)

type boardQualcommSession interface {
	Read(context.Context, uint32, uint64, uint64, uint64, io.Writer) error
	Execute(context.Context, *qdl.Plan) error
	Reset(context.Context) error
}

// Bound work between programmer responses on the Pixi 7 eMMC. The negotiated
// USB payload is still at most 8 KiB within each 16 MiB command.
const pixiProgramBytes = 16 * 1024 * 1024

func pixiTransferProgress(out io.Writer) func(string, uint64, uint64) {
	var last uint64
	return func(label string, done, total uint64) {
		if total <= pixiProgramBytes {
			return
		}
		if done != total && done < last+pixiProgramBytes {
			return
		}
		phase := "Sent"
		if label == "read" {
			phase = "Read back"
		}
		fmt.Fprintf(out, "%s %d of %d MiB (%d%%)\n", phase, done>>20, total>>20, done*100/total)
		last = done
		if done == total {
			last = 0
		}
	}
}

// A failed reset acknowledgment must not turn a completed write into an
// "incomplete flash" or trigger a reconnect/write retry. The target may already
// be rebooting even when its final reply was lost.
type boardRebootUnconfirmedError struct {
	err      error
	verified bool
}

func (e *boardRebootUnconfirmedError) Error() string {
	status := "post-write verification skipped"
	if e.verified {
		status = "image verified"
	}
	return fmt.Sprintf("%s; reboot was requested but not confirmed: %v", status, e.err)
}
func (e *boardRebootUnconfirmedError) Unwrap() error { return e.err }

type boardPrefixedTransport struct {
	qdl.Transport
	prefix []byte
	ended  bool
}

func (p *boardPrefixedTransport) Read(ctx context.Context, out []byte) (int, error) {
	if len(p.prefix) > 0 {
		n := copy(out, p.prefix)
		p.prefix = p.prefix[n:]
		p.ended = false
		return n, nil
	}
	n, err := p.Transport.Read(ctx, out)
	p.ended = false
	if boundary, ok := p.Transport.(qdl.TransferBoundary); ok {
		p.ended = boundary.LastReadEndedTransfer()
	}
	return n, err
}
func (p *boardPrefixedTransport) LastReadEndedTransfer() bool { return p.ended }

func executeBoardQualcomm(ctx context.Context, plans []*boardFlashPlan, device qdl.DeviceInfo, out io.Writer) error {
	p := plans[0]
	transport, err := qdl.OpenSelectedDevice(ctx, device)
	if err != nil {
		if errors.Is(err, qdl.ErrDeviceNotFound) {
			return fmt.Errorf("%w: %v", errBoardConnectAgain, err)
		}
		return err
	}
	defer transport.Close()
	fmt.Fprintf(out, "Device: %s\n", device.ID)
	session, err := initializeBoardQualcomm(ctx, transport, p.programmer, p.release.Loader.ReadMode, out, 2*time.Second)
	if err != nil {
		return err
	}
	for _, plan := range plans {
		if err := ctx.Err(); err != nil {
			return err
		}
		if err := verifyAndWriteBoardQualcomm(ctx, plan, session, out); err != nil {
			return fmt.Errorf("%s: %w", plan.options.action, err)
		}
	}
	return nil
}
func initializeBoardQualcomm(ctx context.Context, t qdl.Transport, programmer, readMode string, out io.Writer, probeTimeout time.Duration) (*qdl.Firehose, error) {
	// Only an observed Sahara HELLO selects upload. A quiet resident session
	// still needs a Configure ACK before any read/write; silence is not proof.
	probe, cancel := context.WithTimeout(ctx, probeTimeout)
	var prefix []byte
	for len(prefix) < 8 {
		buffer := make([]byte, 8-len(prefix))
		n, err := t.Read(probe, buffer)
		if n < 0 || n > len(buffer) {
			cancel()
			return nil, errors.New("invalid transport read length")
		}
		if n > 0 {
			prefix = append(prefix, buffer[:n]...)
		}
		if err != nil {
			if errors.Is(err, context.DeadlineExceeded) && ctx.Err() == nil {
				break
			}
			cancel()
			return nil, err
		}
		if n == 0 {
			select {
			case <-probe.Done():
				cancel()
				if ctx.Err() != nil {
					return nil, ctx.Err()
				}
				goto probed
			case <-time.After(time.Millisecond):
			}
		}
	}
probed:
	cancel()
	transport := &boardPrefixedTransport{Transport: t, prefix: prefix}
	if len(prefix) > 0 && prefix[0] != '<' && prefix[0] != 0x00 && prefix[0] != '\r' && prefix[0] != '\n' && prefix[0] != ' ' {
		if len(prefix) < 8 || binary.LittleEndian.Uint32(prefix[:4]) != 1 || binary.LittleEndian.Uint32(prefix[4:8]) != 48 {
			return nil, errors.New("target is not a fresh Sahara HELLO or responding Firehose session; manually re-enter EDL")
		}
		fmt.Fprintln(out, "Uploading the matching Alcatel programmer...")
		if err := qdl.UploadProgrammer(ctx, transport, programmer, qdl.SaharaOptions{Timeout: 30 * time.Second, AllowDonePending: true}); err != nil {
			return nil, fmt.Errorf("Sahara: %w; no reset was requested", err)
		}
	}
	firehose := qdl.NewFirehose(transport, qdl.FirehoseOptions{
		MemoryName: "emmc", MaxPayloadSize: 8192, ReadMode: readMode, Timeout: 30 * time.Second,
		RawWriteTimeout: 2 * time.Minute, MaxProgramSectors: pixiProgramBytes / 512,
		Progress: pixiTransferProgress(out),
	})
	if err := firehose.Configure(ctx); err != nil {
		return nil, fmt.Errorf("programmer startup was not confirmed: %w; manually re-enter EDL if needed", err)
	}
	return firehose, nil
}
func verifyAndWriteBoardQualcomm(ctx context.Context, p *boardFlashPlan, session boardQualcommSession, out io.Writer) error {
	var evidence [2]boardGPTEvidence
	for index, record := range []boardGPTRecord{p.release.Layout.Primary, p.release.Layout.Backup} {
		var data bytes.Buffer
		if err := session.Read(ctx, 0, record.StartSector, record.NumSectors, 512, &data); err != nil {
			return fmt.Errorf("read captured GPT before flash: %w; no image write was requested", err)
		}
		if uint64(data.Len()) != record.NumSectors*512 {
			return errors.New("live GPT read length differs; no image write was requested")
		}
		digest := sha256.Sum256(data.Bytes())
		if p.release.Layout.Validation == "" && hex.EncodeToString(digest[:]) != record.SHA256 {
			return errors.New("connected device GPT differs from this package's capture; no image write was requested")
		}
		headerLBA := uint64(1)
		if index == 1 {
			headerLBA = p.release.Layout.DiskSectors - 1
		}
		var err error
		evidence[index], err = validateBoardGPT(data.Bytes(), record, headerLBA, p.release, p.selected)
		if err != nil {
			return fmt.Errorf("live GPT validation: %w; no image write was requested", err)
		}
		if p.options.action == "splash" {
			if _, err := validateBoardGPT(data.Bytes(), record, headerLBA, p.release, alcatelSplashAboot); err != nil {
				return fmt.Errorf("live aboot partition validation: %w; no image write requested", err)
			}
		}
	}
	if evidence[0] != evidence[1] {
		return errors.New("live primary and backup GPT disagree; no image write was requested")
	}
	if p.release.Layout.Validation == "model-gpt-crc" {
		// Model facts deliberately omit unit UUIDs. Read the existing OEM
		// bootloader to establish this supported board revision independently
		// of the model's partition geometry. This never writes aboot or NV.
		var bootloader bytes.Buffer
		if err := session.Read(ctx, 0, alcatelSplashAboot.StartSector, alcatelSplashAboot.PartitionSectors, 512, &bootloader); err != nil {
			return fmt.Errorf("read model bootloader compatibility: %w; no image write was requested", err)
		}
		value := sha256.Sum256(bootloader.Bytes())
		if uint64(bootloader.Len()) != alcatelSplashAboot.PartitionSectors*512 || hex.EncodeToString(value[:]) != alcatelSplashAbootSHA256 {
			return errors.New("connected bootloader revision is not in this device model; no image write was requested")
		}
	}
	if err := p.revalidate(); err != nil {
		return err
	}
	if p.options.action == "splash" {
		if err := prepareAlcatelSplashWrite(ctx, p, session, out); err != nil {
			return err
		}
	}
	fmt.Fprintf(out, "Verified live GPT and %s partition.\n", p.selected.Partition)
	update, err := p.planUpdate(out, func(slot boardHashSlot) ([]byte, error) {
		var b bytes.Buffer
		err := session.Read(ctx, 0, slot.sector, slot.length/512, 512, &b)
		return b.Bytes(), err
	})
	if err != nil {
		return fmt.Errorf("%w; no image write was requested", err)
	}
	writeAndVerify := func() error {
		write := func(plan *qdl.Plan) error {
			if err := session.Execute(ctx, plan); err != nil {
				return fmt.Errorf("flash stopped: %w; %s may be incomplete; no reset was requested", err, p.selected.Partition)
			}
			return nil
		}
		if update.Bytes == p.bytes {
			if err := write(p.qualcomm); err != nil {
				return err
			}
		} else {
			for _, r := range update.Ranges {
				sub, err := p.qualcomm.ProgramRange(r.Offset, r.Length)
				if err != nil {
					return err
				}
				if err := write(sub); err != nil {
					return err
				}
			}
		}
		if p.options.verifyWrite() {
			return verifyBoardQualcommImage(ctx, p, session, out)
		}
		return nil
	}
	writeList := func(file *os.File, length uint64, _ bool) error {
		plan, err := boardProgram(file.Name(), "diamond-hashlist", update.slot.sector, length)
		if err != nil {
			return err
		}
		return session.Execute(ctx, plan)
	}
	if err := update.apply(ctx, p, out, writeAndVerify, writeList); err != nil {
		return err
	}
	if p.options.reboot {
		if err := ctx.Err(); err != nil {
			return fmt.Errorf("no reset was requested: %w", err)
		}
		fmt.Fprintln(out, "Requesting normal reboot (--reboot)...")
		if err := session.Reset(ctx); err != nil {
			return &boardRebootUnconfirmedError{err: err, verified: p.options.verifyWrite()}
		}
	}
	return nil
}

func verifyBoardQualcommImage(ctx context.Context, p *boardFlashPlan, session boardQualcommSession, out io.Writer) error {
	verified := false
	if p.options.deviceDigest {
		if device, ok := session.(interface {
			Digest(context.Context, uint32, uint64, uint64, uint64) ([sha256.Size]byte, error)
		}); ok {
			err := verifyQualcommRangeDigests(ctx, p, device.Digest)
			if err == nil {
				verified = true
				fmt.Fprintln(out, "Device SHA-256 verified; no full image readback transferred.")
			} else if !errors.Is(err, qdl.ErrDigestUnsupported) {
				return fmt.Errorf("post-write device digest failed: %w; no reset was requested", err)
			}
		}
		if !verified {
			fmt.Fprintln(out, "Programmer does not report device SHA-256; verifying by readback.")
		}
	}
	if !verified {
		fmt.Fprintln(out, "Verifying the written image by SHA-256 readback...")
		hash := sha256.New()
		if err := session.Read(ctx, 0, p.selected.StartSector, p.bytes/512, 512, hash); err != nil {
			return fmt.Errorf("image was written but readback could not be verified: %w; no reset was requested", err)
		}
		if hex.EncodeToString(hash.Sum(nil)) != p.imageHash {
			return fmt.Errorf("%w; no reset was requested", errBoardImageMismatch)
		}
	}
	return nil
}

// Limit programmer work per command; digest only the exact range written.
func verifyQualcommRangeDigests(ctx context.Context, p *boardFlashPlan, digest func(context.Context, uint32, uint64, uint64, uint64) ([sha256.Size]byte, error)) error {
	image, err := os.Open(p.image)
	if err != nil {
		return err
	}
	defer image.Close()
	const chunkSectors = pixiProgramBytes / 512
	total := p.bytes / 512
	whole := sha256.New()
	for offset := uint64(0); offset < total; {
		count := min(chunkSectors, total-offset)
		expected := sha256.New()
		if _, err := io.CopyN(io.MultiWriter(expected, whole), image, int64(count*512)); err != nil {
			return err
		}
		actual, err := digest(ctx, p.selected.PhysicalPartition, p.selected.StartSector+offset, count, 512)
		if err != nil {
			return err
		}
		if !bytes.Equal(actual[:], expected.Sum(nil)) {
			return fmt.Errorf("%w: SHA-256 mismatch at sector %d", errBoardImageMismatch, p.selected.StartSector+offset)
		}
		offset += count
	}
	if hex.EncodeToString(whole.Sum(nil)) != p.imageHash {
		return errors.New("staged image changed during digest verification")
	}
	return nil
}

type boardGPTEvidence struct {
	DiskGUID, ArrayHash     string
	FirstUsable, LastUsable uint64
}

func validateBoardGPT(data []byte, record boardGPTRecord, headerLBA uint64, release boardRelease, image boardImageRecord) (boardGPTEvidence, error) {
	fail := func(message string) (boardGPTEvidence, error) { return boardGPTEvidence{}, errors.New(message) }
	if headerLBA < record.StartSector || headerLBA-record.StartSector >= record.NumSectors {
		return fail("GPT record does not cover its header")
	}
	offset := (headerLBA - record.StartSector) * 512
	if offset+512 > uint64(len(data)) {
		return fail("GPT header is truncated")
	}
	header := data[offset : offset+512]
	if string(header[:8]) != "EFI PART" || binary.LittleEndian.Uint32(header[8:12]) != 0x00010000 {
		return fail("unsupported GPT header")
	}
	size := binary.LittleEndian.Uint32(header[12:16])
	if size < 92 || size > 512 {
		return fail("invalid GPT header size")
	}
	copyHeader := append([]byte(nil), header[:size]...)
	expectedCRC := binary.LittleEndian.Uint32(copyHeader[16:20])
	clear(copyHeader[16:20])
	if crc32.ChecksumIEEE(copyHeader) != expectedCRC {
		return fail("GPT header CRC mismatch")
	}
	current, alternate := binary.LittleEndian.Uint64(header[24:32]), binary.LittleEndian.Uint64(header[32:40])
	expectedAlternate := release.Layout.DiskSectors - 1
	if headerLBA != 1 {
		expectedAlternate = 1
	}
	if current != headerLBA || alternate != expectedAlternate {
		return fail("GPT disk/header addresses disagree")
	}
	first, last := binary.LittleEndian.Uint64(header[40:48]), binary.LittleEndian.Uint64(header[48:56])
	if first < 2 || first > last || last >= release.Layout.DiskSectors-1 {
		return fail("invalid GPT usable interval")
	}
	guid := fmt.Sprintf("%08x-%04x-%04x-%x-%x", binary.LittleEndian.Uint32(header[56:60]), binary.LittleEndian.Uint16(header[60:62]), binary.LittleEndian.Uint16(header[62:64]), header[64:66], header[66:72])
	if release.Layout.Validation == "" && guid != strings.ToLower(release.Layout.DiskGUID) {
		return fail("GPT disk GUID differs from package")
	}
	if bytes.Equal(header[56:72], make([]byte, 16)) {
		return fail("GPT disk GUID is empty")
	}
	entriesLBA := binary.LittleEndian.Uint64(header[72:80])
	count := uint64(binary.LittleEndian.Uint32(header[80:84]))
	entrySize := uint64(binary.LittleEndian.Uint32(header[84:88]))
	if count == 0 || entrySize < 128 || entrySize > 1024 || entrySize%8 != 0 || count > boardGPTLimit/entrySize || entriesLBA < record.StartSector {
		return fail("invalid GPT partition array bounds")
	}
	if entriesLBA-record.StartSector > uint64(len(data))/512 {
		return fail("GPT partition array is outside captured bytes")
	}
	entriesOffset := (entriesLBA - record.StartSector) * 512
	length := count * entrySize
	if entriesOffset > uint64(len(data)) || length > uint64(len(data))-entriesOffset {
		return fail("GPT partition array is outside captured bytes")
	}
	entries := data[entriesOffset : entriesOffset+length]
	if crc32.ChecksumIEEE(entries) != binary.LittleEndian.Uint32(header[88:92]) {
		return fail("GPT partition array CRC mismatch")
	}
	if release.Layout.Validation == "model-gpt-crc" {
		if err := validateLiveBoardModel(header, entries, headerLBA, release); err != nil {
			return fail(err.Error())
		}
	}
	matches := 0
	for index := uint64(0); index < count; index++ {
		entry := entries[index*entrySize : (index+1)*entrySize]
		if bytes.Equal(entry[:16], make([]byte, 16)) {
			continue
		}
		var words []uint16
		for pos := 56; pos < 128; pos += 2 {
			word := binary.LittleEndian.Uint16(entry[pos : pos+2])
			if word == 0 {
				break
			}
			words = append(words, word)
		}
		if string(utf16.Decode(words)) != image.Partition {
			continue
		}
		start, end := binary.LittleEndian.Uint64(entry[32:40]), binary.LittleEndian.Uint64(entry[40:48])
		if start < first || end > last || end < start || start != image.StartSector || end-start+1 != image.PartitionSectors {
			return fail("selected partition differs from package bounds")
		}
		matches++
	}
	if matches != 1 {
		return fail("selected partition is missing or ambiguous in GPT")
	}
	arrayHash := sha256.Sum256(entries)
	return boardGPTEvidence{guid, hex.EncodeToString(arrayHash[:]), first, last}, nil
}
