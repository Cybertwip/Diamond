package main

import (
	"bytes"
	"context"
	"encoding/binary"
	"encoding/json"
	"errors"
	"io"
	"os"
	"path/filepath"
	"powerengine/deployment/internal/qdl"
	"strings"
	"testing"
)

func splashTestImage(board string) []byte {
	if board == "alcatel-pixi7" {
		b := make([]byte, alcatelSplashImageBytes)
		copy(b, "SPLASH!!")
		binary.LittleEndian.PutUint32(b[8:12], 600)
		binary.LittleEndian.PutUint32(b[12:16], 1024)
		copy(b[512:], []byte{0x22, 0x50, 0xf2})
		return b
	}
	b := bytes.Repeat([]byte{0xff}, 1024)
	binary.LittleEndian.PutUint32(b, 0x58881688)
	binary.LittleEndian.PutUint32(b[4:], 512)
	clear(b[8:40])
	copy(b[8:], "LK")
	return b
}
func TestSplashFormatsRejectWrongLayouts(t *testing.T) {
	for _, board := range []string{"alcatel-pixi7", "j36-ultra"} {
		good := splashTestImage(board)
		path := filepath.Join(t.TempDir(), "image")
		for _, index := range []int{-1, 0, 8, 40} {
			data := append([]byte(nil), good...)
			if index >= 0 {
				data[index] ^= 0x40
			}
			if err := os.WriteFile(path, data, 0600); err != nil {
				t.Fatal(err)
			}
			err := validateBoardSplash(path, uint64(len(data)), board)
			if (err == nil) != (index == -1) {
				t.Fatalf("%s mutation %d: %v", board, index, err)
			}
		}
	}
}

func TestAlcatelOriginalBackupHeaderAndExtent(t *testing.T) {
	good := make([]byte, alcatelSplashSectors*512)
	copy(good, splashTestImage("alcatel-pixi7"))
	// The tail can contain OEM data and must not be interpreted or discarded.
	good[len(good)-1] = 0x7f
	path := filepath.Join(t.TempDir(), "original.bin")
	for _, mutation := range []string{"valid", "raw-blocks", "short", "magic", "dimensions", "compressed", "unknown-blocks", "metadata"} {
		data := append([]byte(nil), good...)
		switch mutation {
		case "raw-blocks":
			binary.LittleEndian.PutUint32(data[20:24], uint32((alcatelSplashImageBytes-512)/512))
		case "short":
			data = data[:len(data)-1]
		case "magic":
			data[0] ^= 1
		case "dimensions":
			binary.LittleEndian.PutUint32(data[8:12], 1024)
		case "compressed":
			binary.LittleEndian.PutUint32(data[16:20], 1)
		case "unknown-blocks":
			binary.LittleEndian.PutUint32(data[20:24], 12)
		case "metadata":
			data[511] = 1
		}
		if err := os.WriteFile(path, data, 0600); err != nil {
			t.Fatal(err)
		}
		err := validateAlcatelSplashBackup(path)
		wantValid := mutation == "valid" || mutation == "raw-blocks"
		if (err == nil) != wantValid {
			t.Fatalf("%s: %v", mutation, err)
		}
	}
}
func (f *boardFixture) addSplash(t *testing.T) {
	t.Helper()
	data := splashTestImage(f.release.Board)
	image := boardImageRecord{SHA256: boardTestHash(data), SizeBytes: uint64(len(data)), SectorSize: 512}
	if f.release.Board == "j36-ultra" {
		image.Filename, image.Partition = "diamond-lk.img", "UBOOT"
		image.StartSector, image.PartitionSectors = j36UltraScatterLKOffset/512, j36UltraScatterLKSize/512
	} else {
		f.release.Layout.DiskSectors = 16000000
		f.release.Layout.Backup.StartSector = f.release.Layout.DiskSectors - f.release.Layout.Backup.NumSectors
		image.Filename, image.Partition = "splash.img", "splash"
		image.StartSector, image.PartitionSectors = alcatelSplashStart, alcatelSplashSectors
	}
	f.files[image.Filename] = data
	f.release.Images["splash"] = image
	f.write(t)
}

func TestBoardOnlyBootAndSplashDoNotNeedApps(t *testing.T) {
	for _, board := range []string{"j36-ultra", "alcatel-pixi7"} {
		t.Run(board, func(t *testing.T) {
			f := newBoardFixture(t, board)
			delete(f.files, f.release.Images["apps"].Filename)
			delete(f.release.Images, "apps")
			if validateBoardRelease(f.release, board) == nil {
				t.Fatal("an incomplete paired release was accepted")
			}
			f.release.Role = "board-only"
			f.addSplash(t)
			for _, action := range []string{"diamond", "splash"} {
				o := f.options(action)
				o.dryRun = true
				if err := executeBoardCommand(context.Background(), f.root, o, strings.NewReader(""), io.Discard, boardServices{}); err != nil {
					t.Fatal(err)
				}
			}
		})
	}
}

func TestSplashDryRunCreatesNoBackupAndNeverEnumerates(t *testing.T) {
	f := newBoardFixture(t, "alcatel-pixi7")
	f.addSplash(t)
	o := f.options("splash")
	o.dryRun = true
	if err := executeBoardCommand(context.Background(), f.root, o, strings.NewReader(""), io.Discard, boardServices{}); err != nil {
		t.Fatal(err)
	}
	if _, err := os.Stat(filepath.Join(f.root, "firmware/backups")); !os.IsNotExist(err) {
		t.Fatal("dry run created backup destination", err)
	}
	for _, board := range []string{"alcatel-pixi7", "j36-ultra"} {
		if _, err := parseBoardOptions([]string{board, "splash", "--yes", "--reboot"}); err != nil {
			t.Fatal(err)
		}
	}
}
func TestJ36SplashRejectsGuessedAmbiguousOrOverlappingMap(t *testing.T) {
	good := mtkLivePartition{Name: "UBOOT", Offset: j36UltraScatterLKOffset, Size: j36UltraScatterLKSize, Source: "PMT@0xe8f00000"}
	if err := validateJ36SplashPartitions([]mtkLivePartition{good}); err != nil {
		t.Fatal(err)
	}
	for _, source := range []string{"scatter", "scatter-fallback", "MBR@0x380000", "GPT", ""} {
		p := good
		p.Source = source
		if err := validateJ36SplashPartitions([]mtkLivePartition{p}); err == nil {
			t.Fatal("accepted unverified", source)
		}
	}
	wrong := good
	wrong.Offset += 512
	overlap := good
	overlap.Name = "boot"
	overlap.Offset += 512
	for _, parts := range [][]mtkLivePartition{nil, {wrong}, {good, good}, {good, overlap}} {
		if err := validateJ36SplashPartitions(parts); err == nil {
			t.Fatal("accepted", parts)
		}
	}
}
func TestSplashBackupIsCompleteDurableAndUnique(t *testing.T) {
	base := filepath.Join(t.TempDir(), "firmware", "backups", "alcatel-pixi7")
	p := &boardFlashPlan{options: boardOptions{board: "alcatel-pixi7", action: "splash"}, backupBase: base, capacity: 1024, selected: boardImageRecord{Partition: "splash", StartSector: 32, PartitionSectors: 2}, imageHash: strings.Repeat("a", 64)}
	data := bytes.Repeat([]byte{0xa5}, 1024)
	read := func(w io.Writer) error { _, e := w.Write(data); return e }
	a, err := saveBoardSplashBackup(context.Background(), p, io.Discard, read)
	if err != nil {
		t.Fatal(err)
	}
	b, err := saveBoardSplashBackup(context.Background(), p, io.Discard, read)
	if err != nil || a == b {
		t.Fatal("backup overwritten", err)
	}
	got, err := os.ReadFile(a)
	if err != nil || !bytes.Equal(got, data) {
		t.Fatal(err)
	}
	meta, err := os.ReadFile(filepath.Join(filepath.Dir(a), "backup.json"))
	if err != nil {
		t.Fatal(err)
	}
	var r map[string]any
	if err := json.Unmarshal(meta, &r); err != nil {
		t.Fatal(err)
	}
	if r["complete"] != true || r["sha256"] != boardTestHash(data) {
		t.Fatal(r)
	}
	if files, err := filepath.Glob(filepath.Join(base, "*", "*.partial")); err != nil || len(files) != 0 {
		t.Fatal("unfinished backup files", files, err)
	}
}

func TestSplashBackupPublishFailureStopsPreflight(t *testing.T) {
	for _, name := range []string{"original.bin", "backup.json"} {
		t.Run(name, func(t *testing.T) {
			p := &boardFlashPlan{backupBase: t.TempDir(), capacity: 512}
			_, err := saveBoardSplashBackup(context.Background(), p, io.Discard, func(w io.Writer) error {
				dirs, err := os.ReadDir(p.backupBase)
				if err != nil || len(dirs) != 1 {
					t.Fatal(dirs, err)
				}
				// A directory blocks the final rename after the file was synced.
				if err := os.Mkdir(filepath.Join(p.backupBase, dirs[0].Name(), name), 0700); err != nil {
					t.Fatal(err)
				}
				_, err = w.Write(make([]byte, p.capacity))
				return err
			})
			if err == nil || !strings.Contains(err.Error(), name) {
				t.Fatalf("failed %s publication did not stop preflight: %v", name, err)
			}
		})
	}
}

func TestSplashBackupFailureNeverProducesCompleteReceipt(t *testing.T) {
	for _, kind := range []string{"short", "long", "error", "cancel"} {
		t.Run(kind, func(t *testing.T) {
			p := &boardFlashPlan{backupBase: t.TempDir(), capacity: 1024}
			ctx, cancel := context.WithCancel(context.Background())
			defer cancel()
			_, err := saveBoardSplashBackup(ctx, p, io.Discard, func(w io.Writer) error {
				switch kind {
				case "short":
					_, e := w.Write(make([]byte, 512))
					return e
				case "long":
					_, e := w.Write(make([]byte, 1025))
					return e
				case "cancel":
					cancel()
					_, e := w.Write(make([]byte, 1024))
					return e
				default:
					return errors.New("read failed")
				}
			})
			if err == nil {
				t.Fatal("accepted failed backup")
			}
			files, _ := filepath.Glob(filepath.Join(p.backupBase, "*", "backup.json"))
			if len(files) != 0 {
				t.Fatal("complete receipt after failure")
			}
		})
	}
}
func TestSplashGateFailurePreventsAnyMTKStart(t *testing.T) {
	path := filepath.Join(t.TempDir(), "diamond-lk.img")
	data := splashTestImage("j36-ultra")
	if err := os.WriteFile(path, data, 0600); err != nil {
		t.Fatal(err)
	}
	port := &segmentedFeedTestPort{t: t}
	calls := 0
	cfg := config{mtkFeedResume: true, mtkFeedNoReset: true, mtkNoWriteRetry: true, mtkBoardContext: context.Background(),
		mtkBeforeBoardWrite: func(*mtkSerialClient, uint32) (uint32, error) { calls++; return 1, errors.New("no live named PMT") }}
	err := feedPayloadMTKSerialSegmented(cfg, mtkFeedPayloadImage{}, path, uint64(len(data)), j36UltraScatterLKOffset, uint64(len(data)), mtkLegacyEMMCPartUser, 8, 0, 1024,
		func(config, mtkFeedPayloadImage) (*mtkSerialClient, mtkFeedHello, func(), error) {
			return &mtkSerialClient{port: port}, mtkFeedHello{}, func() {}, nil
		})
	if err == nil || !strings.Contains(err.Error(), "no live named PMT") || calls != 1 || !port.closed {
		t.Fatal(calls, err)
	}
}

type splashWrongAbootSession struct {
	reads  int
	writes int
	resets int
}

func (s *splashWrongAbootSession) Read(_ context.Context, _ uint32, start, n, sector uint64, w io.Writer) error {
	s.reads++
	if start != alcatelSplashAboot.StartSector {
		return errors.New("unexpected read before aboot identity")
	}
	_, err := io.Copy(w, bytes.NewReader(make([]byte, n*sector)))
	return err
}
func (s *splashWrongAbootSession) Execute(context.Context, *qdl.Plan) error { s.writes++; return nil }
func (s *splashWrongAbootSession) Reset(context.Context) error              { s.resets++; return nil }
func TestUnknownAbootDoesNotBackUpWriteOrReset(t *testing.T) {
	s := &splashWrongAbootSession{}
	base := filepath.Join(t.TempDir(), "not-created")
	p := &boardFlashPlan{backupBase: base}
	err := prepareAlcatelSplashWrite(context.Background(), p, s, io.Discard)
	if err == nil || s.reads != 1 || s.writes != 0 || s.resets != 0 {
		t.Fatal(err, s)
	}
	if _, err := os.Stat(base); !os.IsNotExist(err) {
		t.Fatal("backup started for unknownaboot")
	}
}

type capturedSplashSession struct {
	aboot, splash         []byte
	reads, writes, resets int
}

func (s *capturedSplashSession) Read(_ context.Context, lun uint32, start, count, sector uint64, out io.Writer) error {
	s.reads++
	if lun != 0 || sector != 512 {
		return errors.New("unexpected fixture geometry")
	}
	var data []byte
	switch start {
	case alcatelSplashAboot.StartSector:
		data = s.aboot
	case alcatelSplashStart:
		data = s.splash
	default:
		return errors.New("unexpected fixture read")
	}
	if uint64(len(data)) != count*sector {
		return errors.New("fixture size mismatch")
	}
	_, err := out.Write(data)
	return err
}
func (s *capturedSplashSession) Execute(context.Context, *qdl.Plan) error {
	s.writes++
	return errors.New("fixture must never program")
}
func (s *capturedSplashSession) Reset(context.Context) error {
	s.resets++
	return errors.New("fixture must never reset")
}

func TestCapturedAlcatelOriginalIsAcceptedOffline(t *testing.T) {
	// Optional real fixture. User-owned OEM bytes are not shipped in source.
	dir := os.Getenv("DIAMOND_TEST_ALCATEL_EVIDENCE")
	if dir == "" {
		t.Skip("set DIAMOND_TEST_ALCATEL_EVIDENCE to an extracted evidence directory")
	}
	aboot, err := os.ReadFile(filepath.Join(dir, "aboot.bin"))
	if err != nil {
		t.Fatal(err)
	}
	original, err := os.ReadFile(filepath.Join(dir, "splash.bin"))
	if err != nil {
		t.Fatal(err)
	}
	if boardTestHash(aboot) != alcatelSplashAbootSHA256 || boardTestHash(original) != "44283aeacbeab7a3b0e85fc19440b8da8fbb4066b7ed385fe27fc83801329c47" {
		t.Fatal("fixture does not match the supplied original evidence")
	}
	p := &boardFlashPlan{options: boardOptions{board: "alcatel-pixi7", action: "splash"}, backupBase: t.TempDir(), capacity: alcatelSplashSectors * 512,
		selected: boardImageRecord{Partition: "splash", StartSector: alcatelSplashStart, PartitionSectors: alcatelSplashSectors, SectorSize: 512}}
	s := &capturedSplashSession{aboot: aboot, splash: original}
	if err := prepareAlcatelSplashWrite(context.Background(), p, s, io.Discard); err != nil {
		t.Fatal(err)
	}
	if s.reads != 2 || s.writes != 0 || s.resets != 0 {
		t.Fatalf("unexpected operations: %+v", s)
	}
	paths, err := filepath.Glob(filepath.Join(p.backupBase, "splash-original-*", "original.bin"))
	if err != nil || len(paths) != 1 {
		t.Fatal("missing unique backup", err)
	}
	saved, err := os.ReadFile(paths[0])
	if err != nil || !bytes.Equal(saved, original) {
		t.Fatal("backup changed original bytes", err)
	}
}
