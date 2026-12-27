package main

import (
	"bytes"
	"context"
	"crypto/sha256"
	"encoding/binary"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"os"
	"path/filepath"
	"powerengine/deployment/internal/qdl"
	"strings"
	"testing"
)

func TestBoardOTAFlag(t *testing.T) {
	var help bytes.Buffer
	printBoardHelp(&help)
	if !strings.Contains(help.String(), "--ota [APP ...]") || strings.Contains(help.String(), "--update") {
		t.Fatalf("incorrect OTA usage: %s", help.String())
	}
	for _, board := range []string{"j36-ultra", "alcatel-pixi7", "joinet-j13"} {
		err := runBoardFlash([]string{board, "--update", "--list"}, nil, io.Discard, io.Discard)
		if err == nil || !strings.Contains(err.Error(), board+" --ota") {
			t.Fatalf("%s should redirect users to --ota, got %v", board, err)
		}
	}
	err := runBoardFlash([]string{"unknown", "--ota", "--list"}, nil, io.Discard, io.Discard)
	if err == nil || !strings.Contains(err.Error(), "app updates are unavailable") {
		t.Fatalf("expected unsupported OTA board, got %v", err)
	}
}

func boardTestHash(data []byte) string { sum := sha256.Sum256(data); return hex.EncodeToString(sum[:]) }
func boardTestBoot() []byte {
	data := make([]byte, 6144)
	copy(data, "ANDROID!")
	binary.LittleEndian.PutUint32(data[8:12], 512)
	binary.LittleEndian.PutUint32(data[16:20], 512)
	binary.LittleEndian.PutUint32(data[36:40], 2048)
	return data
}
func boardTestApps() []byte {
	data := make([]byte, 1024*1024)
	binary.LittleEndian.PutUint32(data[1028:1032], 256)
	binary.LittleEndian.PutUint32(data[1048:1052], 2)
	binary.LittleEndian.PutUint16(data[1080:1082], 0xef53)
	copy(data[1144:1160], "DIAMOND_APPS")
	return data
}

type boardFixture struct {
	root, dir       string
	release         boardRelease
	files           map[string][]byte
	primary, backup []byte
}

func newBoardFixture(t *testing.T, board string) *boardFixture {
	t.Helper()
	f := &boardFixture{root: t.TempDir(), files: map[string][]byte{"boot.img": boardTestBoot(), "diamond-apps.img": boardTestApps()}}
	f.dir = filepath.Join(f.root, "build/package/arm", board)
	if err := os.MkdirAll(f.dir, 0700); err != nil {
		t.Fatal(err)
	}
	full := false
	f.release = boardRelease{Schema: "diamond.flash-package.v1", Board: board, Architecture: 32, KernelArch: "arm", KernelOnly: &full, Images: map[string]boardImageRecord{}}
	f.release.Kernel.URL = "https://example.invalid/linux.git"
	f.release.Kernel.Branch = "test"
	f.release.Kernel.Commit = strings.Repeat("a", 40)
	f.release.Kernel.Version = "6.12.test"
	bootStart, bootSize, appsStart, appsSize := j36UltraScatterBootImageOffset/512, j36UltraScatterBootImageSize/512, j36AppsStart/512, j36AppsSize/512
	bootName, appsName := "BOOTIMG", "ANDROID"
	if board == "j36-ultra" {
		f.release.Loader.Filename = "MVIIFlash.bin"
		f.release.Loader.Kind = "mvii-feed"
		f.files["MVIIFlash.bin"] = []byte("synthetic protocol-test payload; never executed")
	} else {
		bootStart, bootSize, appsStart, appsSize = 64, 128, 256, 4096
		bootName, appsName = "boot", "system"
		f.release.Loader.Filename = "prog_firehose.mbn"
		f.release.Loader.Kind = "firehose"
		f.release.Loader.ReadMode = "direct"
		loader, err := os.ReadFile("../../../device/alcatel-9006w/firehose/prog_firehose.mbn")
		if err != nil {
			t.Fatal(err)
		}
		f.files["prog_firehose.mbn"] = loader
		f.release.Layout.DiskSectors = 8192
		f.release.Layout.DiskGUID = "12345678-1234-5678-0102-030405060708"
	}
	for action, item := range map[string]struct {
		name, partition string
		start, size     uint64
	}{"diamond": {"boot.img", bootName, bootStart, bootSize}, "apps": {"diamond-apps.img", appsName, appsStart, appsSize}} {
		f.release.Images[action] = boardImageRecord{Filename: item.name, SHA256: boardTestHash(f.files[item.name]), SizeBytes: uint64(len(f.files[item.name])), Partition: item.partition, StartSector: item.start, PartitionSectors: item.size, SectorSize: 512}
	}
	f.release.Loader.SHA256 = boardTestHash(f.files[f.release.Loader.Filename])
	if board == "alcatel-pixi7" {
		f.primary, f.backup = boardTestGPT(t, f.release)
		f.release.Layout.Primary = boardGPTRecord{0, uint64(len(f.primary) / 512), boardTestHash(f.primary)}
		f.release.Layout.Backup = boardGPTRecord{f.release.Layout.DiskSectors - uint64(len(f.backup)/512), uint64(len(f.backup) / 512), boardTestHash(f.backup)}
	}
	f.write(t)
	return f
}
func TestSharedAppsCannotBlockJ36BootOrOverrunPartition(t *testing.T) {
	f := newBoardFixture(t, "j36-ultra")
	apps := f.release.Images["apps"]
	apps.Filename = sharedAppsName
	apps.SizeBytes = j36AppsSize + (1 << 20)
	f.release.Images["apps"] = apps
	f.write(t)
	if _, err := prepareBoardFlash(f.root, f.options("diamond")); err != nil {
		t.Fatal(err)
	}
	if _, err := prepareBoardFlash(f.root, f.options("apps")); err == nil || !strings.Contains(err.Error(), "ANDROID partition") {
		t.Fatalf("expected the write boundary before file access, got %v", err)
	}
}

func TestArchitectureAppsImage(t *testing.T) {
	for _, board := range []string{"alcatel-pixi7", "j36-ultra"} {
		t.Run(board, func(t *testing.T) {
			f := newBoardFixture(t, board)
			apps := f.release.Images["apps"]
			shared := filepath.Join(filepath.Dir(f.dir), "apps.img")
			if err := os.Rename(filepath.Join(f.dir, apps.Filename), shared); err != nil {
				t.Fatal(err)
			}
			delete(f.files, apps.Filename)
			apps.Filename = "apps.img"
			f.release.Images["apps"] = apps
			f.write(t)
			opts := f.options("apps")
			plan, err := prepareBoardFlash(f.root, opts)
			if err != nil {
				t.Fatal(err)
			}
			resolved, err := filepath.EvalSymlinks(shared)
			if err != nil || plan.image != resolved {
				t.Fatalf("selected %q, expected %q (%v)", plan.image, resolved, err)
			}
			if err := os.WriteFile(shared, []byte("changed"), 0600); err != nil {
				t.Fatal(err)
			}
			if plan.revalidate() == nil {
				t.Fatal("missed replacement after planning")
			}
			if _, err := prepareBoardFlash(f.root, opts); err == nil {
				t.Fatal("accepted wrong shared image")
			}
		})
	}
}

func (f *boardFixture) write(t *testing.T) {
	t.Helper()
	manifest, err := json.MarshalIndent(f.release, "", "  ")
	if err != nil {
		t.Fatal(err)
	}
	f.files["release.json"] = manifest
	var inventory strings.Builder
	for name, data := range f.files {
		if err := os.WriteFile(filepath.Join(f.dir, name), data, 0600); err != nil {
			t.Fatal(err)
		}
		fmt.Fprintf(&inventory, "%s  %s\n", boardTestHash(data), name)
	}
	if err := os.WriteFile(filepath.Join(f.dir, "SHA256SUMS"), []byte(inventory.String()), 0600); err != nil {
		t.Fatal(err)
	}
}
func (f *boardFixture) options(action string) boardOptions {
	return boardOptions{board: f.release.Board, action: action, device: "auto"}
}

func TestBoardVerifyOption(t *testing.T) {
	for _, board := range []string{"j36-ultra", "alcatel-pixi7"} {
		for _, action := range []string{"diamond", "apps", "splash"} {
			for _, verify := range []bool{false, true} {
				args := []string{board, action, "--yes", "--reboot"}
				if verify {
					args = append(args, "--verify")
				}
				o, err := parseBoardOptions(args)
				if err != nil || o.verifyWrite() != verify {
					t.Fatal(args, o, err)
				}
			}
		}
	}
	for _, args := range [][]string{
		{"j36-ultra", "lk", "--verify"},
		{"j36-ultra", "--reboot", "--verify"},
		{"alcatel-pixi7", "apps", "--device-digest"},
		{"alcatel-pixi7", "diagnostic"},
	} {
		if o, err := parseBoardOptions(args); err != nil || !o.verifyWrite() {
			t.Fatal(args, o, err)
		}
	}
	for _, args := range [][]string{
		{"j36-ultra", "apps", "--verify=false"}, {"j36-ultra", "diamond", "--verify", "--verify"},
		{"alcatel-pixi7", "diagnostic", "--verify"}, {"list", "--verify"},
	} {
		if _, err := parseBoardOptions(args); err == nil {
			t.Fatal("accepted", args)
		}
	}
}

func TestBoardImageCommandsRequireBoard(t *testing.T) {
	for _, action := range []string{"apps", "diamond"} {
		for _, flags := range [][]string{nil, {"--verify"}, {"--yes", "--reboot"}, {"--image", "test.img", "--dry-run"}} {
			args := append([]string{action}, flags...)
			if _, err := parseBoardOptions(args); err == nil {
				t.Fatalf("accepted image command without a board: %q", args)
			}
			o, err := parseBoardOptions(append([]string{"j36-ultra"}, args...))
			if err != nil || o.board != "j36-ultra" || o.action != action {
				t.Fatalf("explicit J36 command %q: %+v, %v", args, o, err)
			}
		}
	}
}

func TestBoardCLIOnlyKnownMinimalCommands(t *testing.T) {
	for _, args := range [][]string{{}, {"--help"}, {"j36-ultra", "diamond"}, {"j36-ultra", "apps", "--dry-run"}, {"alcatel-pixi7", "apps", "--yes"}, {"j36-ultra", "apps", "--yes"}, {"j36-ultra", "diamond", "--reboot"}, {"alcatel-pixi7", "diamond", "--yes", "--reboot"}, {"alcatel-9006w", "diamond"}, {"list"}, {"list", "alcatel-pixi7"}} {
		if _, err := parseBoardOptions(args); err != nil {
			t.Fatalf("%v: %v", args, err)
		}
	}
	for _, args := range [][]string{{"-backend", "qdl"}, {"qdl", "read"}, {"run", "payload.bin"}, {"j36-ultra", "diamond", "--raw-offset", "0"}, {"j36-ultra", "diamond", "--reboot=false"}, {"j36-ultra", "diamond", "--reboot", "--reboot"}, {"list", "--reboot"}, {"j36-ultra", "diamond", "--yes=false"}, {"j36-ultra", "diamond", "--yes", "--yes"}, {"j36-ultra", "diamond", "--debug"}, {"j36-ultra", "diamond", "--dry-run=false"}, {"j36-ultra", "apps", "--device", "auto", "--device", "other"}, {"other", "diamond"}, {"list", "--package", "."}} {
		if _, err := parseBoardOptions(args); err == nil {
			t.Fatalf("accepted %v", args)
		}
	}
}
func TestBoardImageOption(t *testing.T) {
	o, err := parseBoardOptions([]string{"alcatel-pixi7", "apps", "--image=some path/apps.img", "--package", "release", "--yes"})
	if err != nil || o.imagePath != "some path/apps.img" || o.packageDir != "release" || !o.yes {
		t.Fatal(o, err)
	}
	for _, args := range [][]string{
		{"j36-ultra", "diamond", "--image"},
		{"j36-ultra", "diamond", "--image="},
		{"j36-ultra", "apps", "--image", "--yes"},
		{"alcatel-pixi7", "splash", "--image", "one", "--image=two"},
		{"alcatel-pixi7", "diagnostic", "--image", "one"},
		{"j36-ultra", "--reboot", "--image", "one"},
		{"list", "--image", "one"},
	} {
		if _, err := parseBoardOptions(args); err == nil {
			t.Fatalf("accepted %v", args)
		}
	}
}

func TestBoardLegacyPackageNames(t *testing.T) {
	f := newBoardFixture(t, "j36-ultra")
	f.addSplash(t)
	apps := f.release.Images["apps"]
	apps.Filename = legacyImages.apps
	f.release.Images["apps"] = apps
	if err := validateBoardRelease(f.release, f.release.Board); err == nil {
		t.Fatal("mixed package names accepted")
	}
	splash := f.release.Images["splash"]
	splash.Filename = legacyImages.lk
	f.release.Images["splash"] = splash
	if err := validateBoardRelease(f.release, f.release.Board); err != nil {
		t.Fatal(err)
	}
	if !isDiamondAppsImage(apps.Filename) || !isDiamondLKImagePath(splash.Filename) {
		t.Fatal("legacy images would skip slot checks")
	}
	data := f.files[diamondImages.apps]
	sb := data[1024:2048]
	clear(sb[120:136])
	copy(sb[120:136], legacyImages.label)
	if err := validateDiamondAppsSuperblock(sb, namesForApps(apps.Filename).label); err != nil {
		t.Fatal(err)
	}
	if err := validateDiamondAppsSuperblock(sb, diamondImages.label); err == nil {
		t.Fatal("mismatched label accepted")
	}
}

func TestBoardImageOverride(t *testing.T) {
	for _, board := range []string{"alcatel-pixi7", "j36-ultra"} {
		for _, action := range []string{"apps", "splash", "diamond"} {
			t.Run(board+"/"+action, func(t *testing.T) {
				f := newBoardFixture(t, board)
				if action == "splash" {
					f.addSplash(t)
				}
				target := f.release.Images[action]
				data := bytes.Clone(f.files[target.Filename])
				if action == "diamond" {
					binary.LittleEndian.PutUint32(data[8:12], 4096)
					data = append(data, make([]byte, 2048)...)
				}
				data[len(data)-1] ^= 1
				path := filepath.Join(f.root, "custom image.img")
				if err := os.WriteFile(path, data, 0600); err != nil {
					t.Fatal(err)
				}
				if err := os.Remove(filepath.Join(f.dir, target.Filename)); err != nil {
					t.Fatal(err)
				}
				o, err := parseBoardOptions([]string{board, action, "--image", path, "--yes"})
				if err != nil {
					t.Fatal(err)
				}
				// Both writers must receive a private copy with the canonical
				// filename, even when the original package image is absent.
				checkSnapshot := func(image string) {
					t.Helper()
					got, err := os.ReadFile(image)
					if err != nil || !bytes.Equal(got, data) || filepath.Base(image) != target.Filename {
						t.Fatalf("wrong snapshot %q: %v", image, err)
					}
				}
				svc := boardServices{
					writeMTK: func(cfg config, image string, _ os.FileInfo) error {
						checkSnapshot(image)
						if cfg.rawOffset != fmt.Sprintf("0x%x", target.StartSector*512) || (cfg.mtkBeforeBoardWrite != nil) != (action == "splash") {
							t.Fatal("incorrect MTK target or splash backup policy")
						}
						return nil
					},
					listQDL: func(context.Context) ([]qdl.DeviceInfo, error) {
						return []qdl.DeviceInfo{{ID: "test"}}, nil
					},
					writeQDL: func(_ context.Context, plans []*boardFlashPlan, _ qdl.DeviceInfo, _ io.Writer) error {
						plan := plans[0]
						checkSnapshot(plan.image)
						op := plan.qualcomm.Operations[0]
						if op.Label != target.Partition || op.NumSectors*512 != uint64(len(data)) || plan.imageHash != boardTestHash(data) {
							t.Fatal("incorrect Qualcomm image or destination", op)
						}
						return nil
					},
				}
				var out bytes.Buffer
				if err := executeBoardCommand(context.Background(), f.root, o, boardNoPromptReader{t}, &out, svc); err != nil {
					t.Fatal(err)
				}
				if !strings.Contains(out.String(), path) || !strings.Contains(out.String(), boardTestHash(data)) || !strings.Contains(out.String(), "--image differs") {
					t.Fatal(out.String())
				}
			})
		}
	}
}

func TestBoardImageOverrideValidation(t *testing.T) {
	f := newBoardFixture(t, "alcatel-pixi7")
	o := f.options("apps")
	o.imagePath = filepath.Join(f.root, "renamed.img")
	if _, err := prepareBoardFlash(f.root, o); err == nil {
		t.Fatal("missing override fell back to packaged image")
	}
	data := boardTestApps()
	data[1144] = 'X'
	if err := os.WriteFile(o.imagePath, data, 0600); err != nil {
		t.Fatal(err)
	}
	if _, err := prepareBoardFlash(f.root, o); err == nil || !strings.Contains(err.Error(), "DIAMOND_APPS") {
		t.Fatal("renamed apps image escaped label validation", err)
	}
	o.action = "diamond"
	if _, err := prepareBoardFlash(f.root, o); err == nil || !strings.Contains(err.Error(), "within 65536 bytes") {
		t.Fatal("oversized override passed boot partition check", err)
	}
}

func TestBoardDryRunAllImagesNeverAccessesDevice(t *testing.T) {
	for _, board := range []string{"j36-ultra", "alcatel-pixi7"} {
		f := newBoardFixture(t, board)
		for _, action := range []string{"diamond", "apps"} {
			o := f.options(action)
			o.dryRun = true
			var out bytes.Buffer
			svc := boardServices{listMTK: func() ([]boardMTKDevice, error) { t.Fatal("dry run enumerated MTK"); return nil, nil }, listQDL: func(context.Context) ([]qdl.DeviceInfo, error) { t.Fatal("dry run enumerated USB"); return nil, nil }}
			if err := executeBoardCommand(context.Background(), f.root, o, strings.NewReader(""), &out, svc); err != nil {
				t.Fatal(board, action, err)
			}
			if !strings.Contains(out.String(), "Dry run passed") {
				t.Fatal(out.String())
			}
			wantLKNote := board == "j36-ultra" && action == "diamond"
			if strings.Contains(out.String(), "flash j36-ultra lk --verify") != wantLKNote {
				t.Fatalf("unexpected LK guidance for %s %s: %s", board, action, out.String())
			}
		}
	}
}
func TestBoardManifestRejectsWrongBoardArchGeometryAndLoaders(t *testing.T) {
	mutations := []func(*boardRelease){func(r *boardRelease) { r.Board = "alcatel-pixi7" }, func(r *boardRelease) { r.Architecture = 64 }, func(r *boardRelease) { r.KernelArch = "arm64" }, func(r *boardRelease) { v := true; r.KernelOnly = &v }, func(r *boardRelease) { r.KernelOnly = nil }, func(r *boardRelease) { v := r.Images["diamond"]; v.StartSector++; r.Images["diamond"] = v }, func(r *boardRelease) { v := r.Images["apps"]; v.PartitionSectors++; r.Images["apps"] = v }, func(r *boardRelease) { v := r.Images["diamond"]; v.Filename = "../boot.img"; r.Images["diamond"] = v }, func(r *boardRelease) { r.Loader.Kind = "firehose" }, func(r *boardRelease) { delete(r.Images, "apps") }}
	for index, mutate := range mutations {
		f := newBoardFixture(t, "j36-ultra")
		mutate(&f.release)
		f.write(t)
		if _, err := prepareBoardFlash(f.root, f.options("diamond")); err == nil {
			t.Fatalf("accepted mutation %d", index)
		}
	}
	f := newBoardFixture(t, "alcatel-pixi7")
	f.release.Loader.SHA256 = strings.Repeat("0", 64)
	f.write(t)
	if _, err := prepareBoardFlash(f.root, f.options("diamond")); err == nil {
		t.Fatal("wrong OEM accepted")
	}
}
func TestBoardRejectsChangedSymlinkOrInvalidImages(t *testing.T) {
	for _, kind := range []string{"hash", "symlink", "boot-header", "apps-size", "apps-label", "inventory-duplicate"} {
		t.Run(kind, func(t *testing.T) {
			f := newBoardFixture(t, "j36-ultra")
			action := "diamond"
			switch kind {
			case "hash":
				if err := os.WriteFile(filepath.Join(f.dir, "boot.img"), []byte("different"), 0600); err != nil {
					t.Fatal(err)
				}
			case "symlink":
				if err := os.Rename(filepath.Join(f.dir, "boot.img"), filepath.Join(f.dir, "elsewhere.img")); err != nil {
					t.Fatal(err)
				}
				if err := os.Symlink("elsewhere.img", filepath.Join(f.dir, "boot.img")); err != nil {
					t.Fatal(err)
				}
			case "boot-header":
				f.files["boot.img"][0] = 'X'
				image := f.release.Images[action]
				image.SHA256 = boardTestHash(f.files[image.Filename])
				f.release.Images[action] = image
				f.write(t)
			case "apps-size":
				action = "apps"
				binary.LittleEndian.PutUint32(f.files["diamond-apps.img"][1028:1032], 255)
				image := f.release.Images[action]
				image.SHA256 = boardTestHash(f.files[image.Filename])
				f.release.Images[action] = image
				f.write(t)
			case "apps-label":
				action = "apps"
				f.files["diamond-apps.img"][1144] = 'X'
				image := f.release.Images[action]
				image.SHA256 = boardTestHash(f.files[image.Filename])
				f.release.Images[action] = image
				f.write(t)
			case "inventory-duplicate":
				p := filepath.Join(f.dir, "SHA256SUMS")
				data, _ := os.ReadFile(p)
				data = append(data, []byte(fmt.Sprintf("%s  boot.img\n", f.release.Images[action].SHA256))...)
				if err := os.WriteFile(p, data, 0600); err != nil {
					t.Fatal(err)
				}
			}
			if _, err := prepareBoardFlash(f.root, f.options(action)); err == nil {
				t.Fatal("invalid package accepted")
			}
		})
	}
}
func TestBoardSnapshotPinsConfirmedBytesAcrossBuildPublication(t *testing.T) {
	f := newBoardFixture(t, "j36-ultra")
	p, err := prepareBoardFlash(f.root, f.options("diamond"))
	if err != nil {
		t.Fatal(err)
	}
	snapshot, cleanup, err := p.snapshot()
	if err != nil {
		t.Fatal(err)
	}
	defer cleanup()
	previous := f.dir + "-previous"
	if err := os.Rename(f.dir, previous); err != nil {
		t.Fatal(err)
	}
	if err := os.Mkdir(f.dir, 0700); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(filepath.Join(f.dir, "boot.img"), []byte("new package"), 0600); err != nil {
		t.Fatal(err)
	}
	digest, _, err := hashBoardFile(snapshot.image, j36UltraScatterBootImageSize)
	if err != nil || digest != p.imageHash {
		t.Fatal(digest, err)
	}
	if err := snapshot.revalidate(); err != nil {
		t.Fatal(err)
	}
}
func TestBoardSnapshotRejectsMutationAfterConfirmation(t *testing.T) {
	f := newBoardFixture(t, "j36-ultra")
	p, err := prepareBoardFlash(f.root, f.options("apps"))
	if err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(p.image, []byte("changed"), 0600); err != nil {
		t.Fatal(err)
	}
	if _, cleanup, err := p.snapshot(); err == nil {
		cleanup()
		t.Fatal("changed bytes copied")
	}
}
func TestBoardConfirmationAndDeviceSelection(t *testing.T) {
	for _, caseName := range []string{"cancel", "multiple", "replace", "confirm"} {
		t.Run(caseName, func(t *testing.T) {
			f := newBoardFixture(t, "j36-ultra")
			calls, writes := 0, 0
			ctx, cancel := context.WithCancel(context.Background())
			defer cancel()
			svc := boardServices{listMTK: func() ([]boardMTKDevice, error) {
				calls++
				devices := []boardMTKDevice{{"/dev/ttyACM0", "USB 0e8d:0003", j36BROMProduct}}
				if caseName == "multiple" {
					if calls == 2 {
						cancel()
					}
					devices = append(devices, boardMTKDevice{"/dev/ttyACM1", "USB 0e8d:0003", j36BROMProduct})
				}
				if caseName == "replace" && calls > 1 {
					devices[0].Description = "different device"
				}
				return devices, nil
			}, connectMTK: func(ctx context.Context, cfg config, payload mtkFeedPayloadImage, device boardMTKDevice) (*mtkSerialClient, mtkFeedHello, func(), error) {
				if caseName == "replace" {
					return nil, mtkFeedHello{}, func() {}, errBoardConnectAgain
				}
				return &mtkSerialClient{}, mtkFeedHello{}, func() {}, nil
			}, writeMTK: func(cfg config, image string, info os.FileInfo) error {
				if cfg.mtkSessionConnect == nil || !cfg.mtkNoWriteRetry {
					t.Fatal("missing deferred connection/write-once policy")
				}
				if _, _, _, err := cfg.mtkSessionConnect(cfg, mtkFeedPayloadImage{}); err != nil {
					return err
				}
				writes++
				if !cfg.mtkFeedNoReset || cfg.mtkFeedReboot || !cfg.mtkFeedRebootSet || !cfg.mtkFeedReuse || !cfg.mtkFeedResume || cfg.rawOffset != "0x1f40000" {
					t.Fatalf("wrong policy: %+v", cfg)
				}
				if strings.HasPrefix(image, f.dir) || info.Size() != 6144 {
					t.Fatal("unsealed source used")
				}
				return nil
			}}
			input := "FLASH\n"
			if caseName == "cancel" {
				input = "no\n"
			}
			var out bytes.Buffer
			err := executeBoardCommand(ctx, f.root, f.options("diamond"), strings.NewReader(input), &out, svc)
			if caseName == "multiple" && (!errors.Is(err, context.Canceled) || calls != 2) {
				t.Fatal("did not wait for a unique BROM device", calls, err)
			}
			if caseName == "cancel" && calls != 0 {
				t.Fatal("enumerated before confirmation")
			}
			if caseName == "confirm" {
				if err != nil || writes != 1 {
					t.Fatal(err, writes)
				}
			} else if err == nil || writes != 0 {
				t.Fatal("unexpected write", err, writes)
			}
		})
	}
}
func TestBoardPrivateCaptureSurfaceIsReadOnly(t *testing.T) {
	valid := []string{"--device", "usb:020:008:0", "--start-sector", "0", "--num-sectors", "64", "--output", "backup.bin", "--resident", "--direct"}
	got, err := captureReadOptions(valid)
	if err != nil || got["resident"] != "true" || got["direct"] != "true" {
		t.Fatal(got, err)
	}
	for _, extra := range [][]string{{"--rawprogram", "x.xml"}, {"--programmer", "x.mbn"}, {"--reboot"}, {"--storage", "ufs"}, {"--physical-partition", "1"}, {"--debug"}, {"--device", "auto"}} {
		if _, err := captureReadOptions(append(append([]string{}, valid...), extra...)); err == nil {
			t.Fatal(extra)
		}
	}
	for _, count := range []string{"0", "524289", "18446744073709551615"} {
		args := append([]string{}, valid...)
		args[5] = count
		if _, err := captureReadOptions(args); err == nil {
			t.Fatal(count)
		}
	}
}
func TestBoardLinuxDiscoveryFiltersOtherVendorsAndConsole(t *testing.T) {
	root := t.TempDir()
	sysRoot := filepath.Join(root, "tty")
	if err := os.Mkdir(sysRoot, 0700); err != nil {
		t.Fatal(err)
	}
	for name, pair := range map[string][]string{"ttyACM0": {"0e8d", "0003"}, "ttyACM1": {"05c6", "9008"}, "ttyACM2": {"0e8d", "4d56"}, "ttyUSB0": {"0e8d", "2000"}} {
		device := filepath.Join(root, name, "usb", "interface")
		if err := os.MkdirAll(device, 0700); err != nil {
			t.Fatal(err)
		}
		for file, value := range map[string]string{"idVendor": pair[0], "idProduct": pair[1], "bcdDevice": "0201\n", "speed": "480\n"} {
			if err := os.WriteFile(filepath.Join(filepath.Dir(device), file), []byte(value), 0600); err != nil {
				t.Fatal(err)
			}
		}
		if err := os.Mkdir(filepath.Join(sysRoot, name), 0700); err != nil {
			t.Fatal(err)
		}
		if err := os.Symlink(device, filepath.Join(sysRoot, name, "device")); err != nil {
			t.Fatal(err)
		}
		link := j36TTYLinkAt(sysRoot, filepath.Join("/dev", name))
		if name == "ttyACM0" {
			physical, err := filepath.EvalSymlinks(filepath.Dir(device))
			if err != nil || link.path != physical || link.mbps != 480 || !link.loader {
				t.Fatalf("unexpected loader link %+v, expected %q: %v", link, physical, err)
			}
		} else if link != (j36USBLink{}) {
			t.Fatalf("matched an unrelated USB device %s: %+v", name, link)
		}
	}
	devices, err := listLinuxBoardMTKDevices(sysRoot, "/dev")
	if err != nil || len(devices) != 2 {
		t.Fatal(devices, err)
	}
	if devices[0].ID != "/dev/ttyACM0" || devices[1].ID != "/dev/ttyUSB0" {
		t.Fatal(devices)
	}
}
func TestBoardListDoesNotOpenDevices(t *testing.T) {
	var out bytes.Buffer
	svc := boardServices{listMTK: func() ([]boardMTKDevice, error) {
		return []boardMTKDevice{{"/dev/ttyACM0", "USB 0e8d:0003", j36BROMProduct}}, nil
	}, listQDL: func(context.Context) ([]qdl.DeviceInfo, error) {
		return []qdl.DeviceInfo{{ID: "usb:020:008:0", VendorID: 0x05c6, ProductID: 0x9008}}, nil
	}, writeMTK: func(config, string, os.FileInfo) error { t.Fatal("list write"); return nil }, writeQDL: func(context.Context, []*boardFlashPlan, qdl.DeviceInfo, io.Writer) error {
		t.Fatal("list write")
		return nil
	}}
	if err := listBoardDevices(context.Background(), "", &out, svc); err != nil {
		t.Fatal(err)
	}
	if !strings.Contains(out.String(), "j36-ultra") || !strings.Contains(out.String(), "Qualcomm EDL") {
		t.Fatal(out.String())
	}
}
