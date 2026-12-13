package main

import (
	"bytes"
	"context"
	"encoding/binary"
	"errors"
	"io"
	"os"
	"path/filepath"
	"strconv"
	"testing"

	"powerengine/deployment/internal/imageplan"
	"powerengine/deployment/internal/qdl"
)

type hashDevice struct {
	*boardFakeSession
	base      uint64
	storage   []byte
	readsAt   []uint64
	programs  []qdl.Operation
	failImage bool
}

func (s *hashDevice) Read(ctx context.Context, part uint32, sector, count, size uint64, w io.Writer) error {
	if sector < s.base || sector >= s.base+uint64(len(s.storage))/512 {
		return s.boardFakeSession.Read(ctx, part, sector, count, size, w)
	}
	start := (sector - s.base) * size
	s.readsAt = append(s.readsAt, start)
	_, err := w.Write(s.storage[start : start+count*size])
	return err
}

func (s *hashDevice) Execute(_ context.Context, plan *qdl.Plan) error {
	if err := plan.Validate(); err != nil {
		return err
	}
	for _, op := range plan.Operations {
		s.programs = append(s.programs, op)
		if op.Label != "diamond-hashlist" && s.failImage {
			return errors.New("interrupted")
		}
		sector, err := strconv.ParseUint(op.StartSector, 10, 64)
		if err != nil {
			return err
		}
		source, err := os.ReadFile(op.Filename)
		if err != nil {
			return err
		}
		start := (sector - s.base) * 512
		copy(s.storage[start:start+op.DataBytes], source[op.FileOffset:op.FileOffset+op.DataBytes])
	}
	return nil
}

func TestPixiHashListLifecycle(t *testing.T) {
	const block = imageplan.BlockBytes
	f := newBoardFixture(t, "alcatel-pixi7")
	app := f.release.Images["apps"]
	app.PartitionSectors = 4 * block / 512
	f.release.Layout.DiskSectors = 16384
	f.release.Images["apps"] = app
	f.primary, f.backup = boardTestGPT(t, f.release)
	f.release.Layout.Primary.SHA256 = boardTestHash(f.primary)
	f.release.Layout.Backup = boardGPTRecord{f.release.Layout.DiskSectors - 2, 2, boardTestHash(f.backup)}
	image := append(boardTestApps(), make([]byte, 2*block)...)
	binary.LittleEndian.PutUint32(image[1028:], 3*256)
	s := &hashDevice{boardFakeSession: &boardFakeSession{fixture: f}, base: app.StartSector, storage: make([]byte, 4*block)}
	run := func(wantError bool) {
		t.Helper()
		app.SizeBytes, app.SHA256 = uint64(len(image)), boardTestHash(image)
		f.files[app.Filename], f.release.Images["apps"] = image, app
		f.write(t)
		p, err := prepareBoardFlash(f.root, f.options("apps"))
		if err != nil {
			t.Fatal(err)
		}
		p, cleanup, err := p.snapshot()
		if err != nil {
			t.Fatal(err)
		}
		defer cleanup()
		s.programs, s.readsAt = nil, nil
		err = verifyAndWriteBoardQualcomm(context.Background(), p, s, io.Discard)
		if (err != nil) != wantError {
			t.Fatal(err)
		}
		if !wantError && (!bytes.Equal(image, s.storage[:len(image)]) || len(s.readsAt) != 2 ||
			s.readsAt[0] != 4*block-512 || s.readsAt[1] != 0) {
			t.Fatalf("expected one list lookup and one complete verification, got %v", s.readsAt)
		}
	}
	run(false)
	if len(s.programs) != 2 || s.programs[0].DataBytes != 3*block || s.programs[1].Label != "diamond-hashlist" {
		t.Fatal(s.programs)
	}
	run(false)
	if len(s.programs) != 0 {
		t.Fatal("identical image was rewritten")
	}
	image[block+9]++
	run(false)
	if len(s.programs) != 3 || s.programs[0].Label != "diamond-hashlist" || s.programs[1].FileOffset != block ||
		s.programs[1].DataBytes != block || s.programs[2].Label != "diamond-hashlist" {
		t.Fatal(s.programs)
	}
	s.storage[123]++ // a different writer changed a previously verified block
	run(true)
	if len(s.programs) != 1 || s.programs[0].Label != "diamond-hashlist" {
		t.Fatal(s.programs)
	}
	run(false)
	if s.programs[0].DataBytes != 3*block {
		t.Fatal("stale list reused")
	}
	s.failImage = true
	image[2*block+5]++
	run(true)
	if len(s.programs) != 2 || len(s.readsAt) != 1 {
		t.Fatal("replayed or committed a failed transfer")
	}
	s.failImage = false
	run(false)
	if s.programs[0].DataBytes != 3*block {
		t.Fatal("interrupted list reused")
	}
}

func TestBoardHashListBoundsAndIntegrity(t *testing.T) {
	p := &boardFlashPlan{options: boardOptions{board: "alcatel-pixi7", action: "diamond"}, bytes: 512,
		selected: boardImageRecord{Partition: "boot", StartSector: 400480, PartitionSectors: 65536, SectorSize: 512}}
	slot, ok := p.hashListSlot()
	if !ok || slot.sector+slot.length/512 != 400480+65536-alcatelBootLogTailBytes/512 {
		t.Fatal(slot)
	}
	m, err := imageplan.Hash(bytes.NewReader(make([]byte, 512)), 512)
	if err != nil {
		t.Fatal(err)
	}
	raw := slot.encode(m)
	if old, ok := slot.decode(raw); !ok || old == nil || old.Digest != m.Digest {
		t.Fatal("unreadable list")
	}
	raw[len(raw)-1]++
	if old, ok := slot.decode(raw); !ok || old != nil {
		t.Fatal("accepted bad checksum")
	}
	raw[16]++
	if _, ok := slot.decode(raw); ok {
		t.Fatal("overwrote unrelated record")
	}
	p.bytes = slot.maxImage + 512
	if _, ok := p.hashListSlot(); ok {
		t.Fatal("overlapping metadata")
	}
	p.bytes = 512
	for _, action := range []string{"diagnostic", "splash"} {
		p.options.action = action
		if _, ok := p.hashListSlot(); ok {
			t.Fatal("metadata on protected partition")
		}
	}
}

func TestJ36BoardHashListChangesOnlyOneBlock(t *testing.T) {
	const block = imageplan.BlockBytes
	const base = j36UltraScatterBootImageOffset
	const capBytes = j36UltraScatterBootImageSize
	image := make([]byte, 2*block+512)
	storage := make([]byte, capBytes)
	path := filepath.Join(t.TempDir(), "boot.img")
	p := &boardFlashPlan{image: path, bytes: uint64(len(image)), options: boardOptions{board: "j36-ultra", action: "diamond"},
		selected: boardImageRecord{Partition: "BOOTIMG", SectorSize: 512, StartSector: base / 512, PartitionSectors: capBytes / 512}}
	slot, ok := p.hashListSlot()
	if !ok {
		t.Fatal("missing BOOTIMG slot")
	}
	old, _ := imageplan.Hash(bytes.NewReader(image), p.bytes)
	copy(storage[capBytes-slot.length:], slot.encode(old))
	image[block+3] = 91
	if err := os.WriteFile(path, image, 0400); err != nil {
		t.Fatal(err)
	}
	p.manifest, _ = imageplan.Hash(bytes.NewReader(image), p.bytes)
	want := make([]byte, capBytes)
	copy(want, image)
	copy(want[capBytes-slot.length:], slot.encode(p.manifest))
	var completed []feedSession
	var starts []uint64
	failed := false
	port := &segmentedFeedTestPort{t: t, image: want, storage: storage, base: base, limit: block, completed: &completed, starts: &starts, failed: &failed}
	connect := func(config, mtkFeedPayloadImage) (*mtkSerialClient, mtkFeedHello, func(), error) {
		return &mtkSerialClient{port: port, feedNoReset: true}, mtkFeedHello{BlockSize: 512, MaxChunk: 65536}, func() {}, nil
	}
	cfg := p.mtkConfig("auto")
	cfg.mtkBoardPlan, cfg.mtkBoardContext = p, context.Background()
	port.markerOffset = slot.sector * 512
	err := feedPayloadMTKSerialSegmented(cfg, mtkFeedPayloadImage{}, path, p.bytes, base, p.bytes, 8, 65536, 0, block, connect)
	if err != nil || !bytes.Equal(storage, want) || len(starts) != 3 || starts[1] != base+block ||
		starts[0] != slot.sector*512 || starts[2] != starts[0] || port.readBytes != p.bytes+slot.length {
		t.Fatal(err, starts, port.readBytes)
	}
}
