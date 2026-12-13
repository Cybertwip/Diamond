package main

import (
	"bytes"
	"context"
	"encoding/binary"
	"io"
	"os"
	"path/filepath"
	"strings"
	"testing"
)

func newDiagnosticFixture(t *testing.T) *boardFixture {
	t.Helper()
	f := newBoardFixture(t, "alcatel-pixi7")
	boot := append(boardTestBoot(), make([]byte, 2048)...)
	binary.LittleEndian.PutUint32(boot[40:44], 512)
	copy(boot[6144:], "QCDT synthetic protocol-only test bytes")
	f.files["boot.img"] = boot
	image := f.release.Images["diamond"]
	image.SizeBytes = uint64(len(boot))
	image.SHA256 = boardTestHash(boot)
	image.PartitionSectors = 65536
	f.release.Images["diamond"] = image
	apps := f.release.Images["apps"]
	apps.StartSector = 70144
	f.release.Images["apps"] = apps
	f.release.Layout.DiskSectors = 81920
	// Keep the complete GPT's ordinary system entry even though this package
	// contains no system image and can write only the BOOT prefix.
	f.primary, f.backup = boardTestGPT(t, f.release)
	f.release.Layout.Primary = boardGPTRecord{0, uint64(len(f.primary) / 512), boardTestHash(f.primary)}
	f.release.Layout.Backup = boardGPTRecord{f.release.Layout.DiskSectors - uint64(len(f.backup)/512), uint64(len(f.backup) / 512), boardTestHash(f.backup)}
	f.release.Role = "diagnostic"
	f.release.ReservedBootTailBytes = alcatelBootLogTailBytes
	f.release.Kernel.Origin = "captured-stock"
	f.release.Kernel.StockBootSHA256 = alcatelStockBootSHA256
	f.release.Kernel.ImageSHA256 = boardTestHash(boot[2048:2560])
	f.release.Kernel.DeviceTreeSHA256 = boardTestHash(boot[6144:6656])
	f.release.Kernel.URL, f.release.Kernel.Branch, f.release.Kernel.Commit, f.release.Kernel.Version = "", "", "", ""
	f.release.Images = map[string]boardImageRecord{"diagnostic": image}
	delete(f.files, "diamond-apps.img")
	if err := os.Remove(filepath.Join(f.dir, "diamond-apps.img")); err != nil {
		t.Fatal(err)
	}
	if err := os.Rename(f.dir, f.dir+"-diagnostic"); err != nil {
		t.Fatal(err)
	}
	f.dir += "-diagnostic"
	f.write(t)
	return f
}

func TestDiagnosticCLIAndSeparatePackage(t *testing.T) {
	if _, err := parseBoardOptions([]string{"alcatel-pixi7", "diagnostic", "--yes", "--reboot"}); err != nil {
		t.Fatal(err)
	}
	if _, err := parseBoardOptions([]string{"j36-ultra", "diagnostic"}); err == nil {
		t.Fatal("accepted Qualcomm recovery on J36")
	}
	f := newDiagnosticFixture(t)
	o := f.options("diagnostic")
	o.dryRun = true
	var output bytes.Buffer
	if err := executeBoardCommand(context.Background(), f.root, o, strings.NewReader(""), &output, boardServices{}); err != nil {
		t.Fatal(err)
	}
	if !strings.Contains(output.String(), "alcatel-pixi7-diagnostic") || !strings.Contains(output.String(), "Dry run passed") {
		t.Fatal(output.String())
	}
	for _, action := range []string{"diamond", "apps"} {
		o := f.options(action)
		o.packageDir = f.dir
		if _, err := prepareBoardFlash(f.root, o); err == nil {
			t.Fatal("diagnostic package accepted for", action)
		}
	}
	normal := newBoardFixture(t, "alcatel-pixi7")
	o = normal.options("diagnostic")
	o.packageDir = normal.dir
	if _, err := prepareBoardFlash(normal.root, o); err == nil {
		t.Fatal("normal package accepted as diagnostic")
	}
}

func TestDiagnosticPlanWritesOnlyBootPrefixAndPreservesTail(t *testing.T) {
	f := newDiagnosticFixture(t)
	p, err := prepareBoardFlash(f.root, f.options("diagnostic"))
	if err != nil {
		t.Fatal(err)
	}
	p, cleanup, err := p.snapshot()
	if err != nil {
		t.Fatal(err)
	}
	defer cleanup()
	session := &boardFakeSession{fixture: f, image: f.files["boot.img"]}
	if err := verifyAndWriteBoardQualcomm(context.Background(), p, session, io.Discard); err != nil {
		t.Fatal(err)
	}
	if session.writes != 1 || session.reads != 3 || len(session.plan.Operations) != 1 {
		t.Fatal("unexpected write/read operations", session.writes, session.reads)
	}
	op := session.plan.Operations[0]
	if op.Kind != "program" || op.Label != "boot" || op.NumSectors*512 != uint64(len(f.files["boot.img"])) || op.NumSectors >= p.selected.PartitionSectors-alcatelBootLogTailBytes/512 {
		t.Fatal("plan writes beyond the declared image prefix", op)
	}
}

func TestDiagnosticRejectsTailOverlapAndMissingProvenance(t *testing.T) {
	for _, change := range []func(*boardRelease){
		func(r *boardRelease) { r.ReservedBootTailBytes = 0 },
		func(r *boardRelease) { r.ReservedBootTailBytes-- },
		func(r *boardRelease) { r.Kernel.Origin = "source-built" },
		func(r *boardRelease) { r.Kernel.StockBootSHA256 = strings.Repeat("a", 64) },
		func(r *boardRelease) { r.Kernel.ImageSHA256 = "" },
		func(r *boardRelease) { r.Kernel.DeviceTreeSHA256 = "" },
		func(r *boardRelease) {
			i := r.Images["diagnostic"]
			i.SizeBytes = i.PartitionSectors*512 - alcatelBootLogTailBytes + 512
			r.Images["diagnostic"] = i
		},
		func(r *boardRelease) { i := r.Images["diagnostic"]; i.Partition = "system"; r.Images["diagnostic"] = i },
		func(r *boardRelease) { r.Images["apps"] = r.Images["diagnostic"] },
	} {
		f := newDiagnosticFixture(t)
		change(&f.release)
		if err := validateBoardRelease(f.release, "alcatel-pixi7"); err == nil {
			t.Fatal("accepted unsafe diagnostic manifest")
		}
	}
	f := newDiagnosticFixture(t)
	image := f.release.Images["diagnostic"]
	image.SizeBytes = image.PartitionSectors*512 - alcatelBootLogTailBytes
	f.release.Images["diagnostic"] = image
	if err := validateBoardRelease(f.release, "alcatel-pixi7"); err != nil {
		t.Fatal("exact prefix boundary rejected", err)
	}
}

func TestDiagnosticComponentBindingRejectsChangedKernel(t *testing.T) {
	f := newDiagnosticFixture(t)
	f.files["boot.img"][2048] ^= 1
	i := f.release.Images["diagnostic"]
	i.SHA256 = boardTestHash(f.files["boot.img"])
	f.release.Images["diagnostic"] = i
	f.write(t)
	if _, err := prepareBoardFlash(f.root, f.options("diagnostic")); err == nil || !strings.Contains(err.Error(), "stock components") {
		t.Fatal("changed kernel passed component binding", err)
	}
}

func TestNormalDiamondHonorsDeclaredProtectedTail(t *testing.T) {
	f := newBoardFixture(t, "alcatel-pixi7")
	if err := validateBoardRelease(f.release, "alcatel-pixi7"); err != nil {
		t.Fatal("legacy manifest rejected", err)
	}
	f.release.ReservedBootTailBytes = alcatelBootLogTailBytes
	if err := validateBoardRelease(f.release, "alcatel-pixi7"); err == nil {
		t.Fatal("normal Diamond accepted a declared tail larger than BOOT")
	}
}
