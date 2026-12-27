// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package main

import (
	"bufio"
	"context"
	"crypto/sha256"
	"encoding/binary"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"os"
	"os/exec"
	"os/signal"
	"path/filepath"
	"runtime"
	"sort"
	"strconv"
	"strings"

	"powerengine/deployment/internal/imageplan"
	"powerengine/deployment/internal/qdl"
)

const alcatelProgrammerSHA256 = "9da07dbe925d832a93a9aae02b7a3f1837adce443f8af4833d38d65c606c74c4"
const alcatelStockBootSHA256 = "3ef71674442952d1b7ad1725debec3769406c3edfa9662206b02479d297fce90"
const alcatelBootLogTailBytes uint64 = 2 * 1024 * 1024
const boardMetadataLimit = 4 * 1024 * 1024
const boardGPTLimit = 8 * 1024 * 1024

// Both generations of v1 packages are in use. Keep the image names, ext4
// label and boot pin together so a package cannot mix the two formats.
type boardImageNames struct {
	apps, lk, label, pin string
}

var diamondImages = boardImageNames{"diamond-apps.img", "diamond-lk.img", "DIAMOND_APPS", "etc/diamond-apps.conf"}

const sharedAppsName = "apps.img"

var legacyImages = boardImageNames{"mixos-apps.img", "mixos-lk.img", "MIXOS_APPS", "etc/mixos-apps.conf"}

func namesForApps(image string) boardImageNames {
	if strings.EqualFold(filepath.Base(image), legacyImages.apps) {
		return legacyImages
	}
	return diamondImages
}

type boardOptions struct {
	board, action, device, packageDir, imagePath string
	worker                                       string
	dryRun, help, yes, reboot, verify            bool
	noPreRead, deviceDigest                      bool
}

func (o boardOptions) verifyWrite() bool {
	return o.verify || o.deviceDigest || o.action == "diagnostic"
}

const j36BROMProduct = 0x0003

type boardMTKDevice struct {
	ID, Description string
	Product         uint16
}

type boardImageRecord struct {
	Filename          string `json:"filename"`
	SHA256            string `json:"sha256"`
	SizeBytes         uint64 `json:"size_bytes"`
	Partition         string `json:"partition"`
	StartSector       uint64 `json:"start_sector"`
	PartitionSectors  uint64 `json:"partition_sectors"`
	SectorSize        uint64 `json:"sector_size"`
	PhysicalPartition uint32 `json:"physical_partition"`
}
type boardGPTRecord struct {
	StartSector uint64 `json:"start_sector"`
	NumSectors  uint64 `json:"num_sectors"`
	SHA256      string `json:"sha256"`
}
type boardRelease struct {
	Role                  string `json:"role,omitempty"`
	ReservedBootTailBytes uint64 `json:"reserved_boot_tail_bytes,omitempty"`
	KernelOnly            *bool  `json:"kernel_only"`
	Schema                string `json:"schema"`
	Board                 string `json:"board"`
	Architecture          int    `json:"architecture"`
	KernelArch            string `json:"kernel_arch"`
	Kernel                struct {
		Origin           string `json:"origin,omitempty"`
		StockBootSHA256  string `json:"stock_boot_sha256,omitempty"`
		ImageSHA256      string `json:"image_sha256,omitempty"`
		DeviceTreeSHA256 string `json:"device_tree_sha256,omitempty"`
		URL              string `json:"url"`
		Branch           string `json:"branch"`
		Commit           string `json:"commit"`
		Version          string `json:"version"`
	} `json:"kernel"`
	Images map[string]boardImageRecord `json:"images"`
	Loader struct {
		Filename string `json:"filename"`
		SHA256   string `json:"sha256"`
		Kind     string `json:"kind"`
		ReadMode string `json:"read_mode,omitempty"`
	} `json:"loader"`
	Layout struct {
		Schema            string                `json:"schema,omitempty"`
		Validation        string                `json:"validation,omitempty"`
		ModelID           string                `json:"model_id,omitempty"`
		ProfileSHA        string                `json:"device_profile_sha256,omitempty"`
		Identity          boardModelIdentity    `json:"identity,omitempty"`
		SectorSize        uint64                `json:"sector_size,omitempty"`
		PhysicalPartition uint32                `json:"physical_partition,omitempty"`
		GPT               boardModelGPT         `json:"gpt,omitempty"`
		Partitions        []boardModelPartition `json:"partitions,omitempty"`
		DiskGUID          string                `json:"disk_guid"`
		DiskSectors       uint64                `json:"disk_sectors"`
		Primary           boardGPTRecord        `json:"gpt_primary"`
		Backup            boardGPTRecord        `json:"gpt_backup"`
	} `json:"layout"`
}

type boardFlashPlan struct {
	options                                     boardOptions
	root, directory, image, payload, programmer string
	imageInfo                                   os.FileInfo
	imageHash                                   string
	manifest                                    imageplan.Manifest
	splashBaseline                              *imageplan.Manifest
	bytes, capacity                             uint64
	files                                       map[string]string
	release                                     boardRelease
	selected                                    boardImageRecord
	qualcomm                                    *qdl.Plan
	backupBase                                  string
}

type boardServices struct {
	listMTK    func() ([]boardMTKDevice, error)
	writeMTK   func(config, string, os.FileInfo) error
	connectMTK func(context.Context, config, mtkFeedPayloadImage, boardMTKDevice) (*mtkSerialClient, mtkFeedHello, func(), error)
	listQDL    func(context.Context) ([]qdl.DeviceInfo, error)
	writeQDL   func(context.Context, []*boardFlashPlan, qdl.DeviceInfo, io.Writer) error
	rebootMTK  func(context.Context, boardMTKDevice, io.Writer) error
	rebootQDL  func(context.Context, string, qdl.DeviceInfo, io.Writer) error
}

func defaultBoardServices() boardServices {
	return boardServices{listMTK: listBoardMTKDevices, writeMTK: feedPayloadMTKSerial,
		connectMTK: connectBoardMTKSession, listQDL: qdl.ListDevices, writeQDL: executeBoardQualcomm,
		rebootMTK: executeBoardRebootMTK, rebootQDL: executeBoardRebootQualcomm}
}

func printBoardHelp(out io.Writer) {
	fmt.Fprintln(out, `Diamond flash
Usage:
  flash [gui]
  flash j36-ultra|alcatel-pixi7|joinet-j13|vizio-m260va-mx gui
  flash j36-ultra|alcatel-pixi7|joinet-j13 --ota [APP ...] [--list | --dry-run | --check]
        [--source DIR] [--arch arm|arm64] [--host IP | --usb | --port PORT]
  flash j36-ultra|alcatel-pixi7 [all] [--verify] [--yes] [--reboot] [--device ID] [--package DIR] [--dry-run]
  flash joinet-j13 [all] [--verify] [--yes] [--reboot] [--serial ID] [--package DIR] [--dry-run]
  flash j36-ultra --reboot [--device ID] [--dry-run]
  flash alcatel-pixi7 --reboot [--device ID] [--dry-run]
  flash j36-ultra ram64|dram --image FILE [--verify] [--yes] [--reboot] [--device ID] [--no-pre-read] [--dry-run]
  flash j36-ultra diamond|apps|lk|splash [--verify] [--image FILE] [--yes] [--reboot] [--device ID] [--package DIR] [--dry-run]
  flash alcatel-pixi7 diamond|apps|splash [--verify] [--image FILE] [--yes] [--reboot] [--device ID] [--package DIR] [--dry-run]
  flash joinet-j13 diamond|apps|splash [--verify] [--package DIR] [--yes] [--reboot] [--dry-run]
  flash joinet-j13 verify|recovery [--package DIR]
  flash gsv1201s [probe] [--compare] [--device VID:PID] [--json]
  flash gsv1201s --dry-run [--image FILE] [--verify] [--yes] [--reboot]
        Adapter inspection only. No verified GSV1201S programmer is available.
  flash vizio-m260va-mx gui|ports|check
  flash vizio-m260va-mx upload|probe|listen|identify --port PORT
  flash vizio-m260va-mx backup --port PORT --backup NEW.bin
  flash vizio-m260va-mx verify --port PORT --image FILE.bin
  flash vizio-m260va-mx flash --image FILE.bin (--dry-run | --port PORT --backup NEW.bin) [--yes]
  flash vizio-m260va-mx check --spi
  flash vizio-m260va-mx upload|probe --spi --port PORT
  flash vizio-m260va-mx backup --spi --port PORT --chip NAME --backup NEW.bin
  flash vizio-m260va-mx verify --spi --port PORT --chip NAME --image STOCK.bin
  flash vizio-m260va-mx flash --spi --image STOCK.bin (--dry-run | --port PORT --chip NAME --backup NEW.bin)
  flash alcatel-pixi7 diagnostic [--yes] [--reboot] [--device ID] [--package DIR] [--dry-run]
  flash list [j36-ultra|alcatel-pixi7|vizio-m260va-mx|gsv1201s]

A board name alone installs the full ARM32 release. Preview it offline with
flash j36-ultra --dry-run. Use flash j36-ultra --yes --verify --reboot for
one install without a prompt. Use all --reboot for a prompted full install.
  J36 Ultra     LK (UBOOT), Diamond (BOOTIMG), apps
  Pixi 7        splash, apps, Diamond (boot). Requires WITH_APPS=1.
                OEM aboot stays in place.
  Joinet J13    splash, apps, Diamond files via rooted stock recovery.
                Requires verified stock backups. Keeps the OEM bootloader.
Full installs take a board --package directory and require its matching
apps image. --image requires an explicit component. See docs/build-and-flash.md.
On J36 and Pixi, --reboot alone still requests a reboot without flashing.
Adding --yes to --reboot now selects a FULL INSTALL.

M260VA upload replaces the Mega 2560 sketch. TV flash uses its VGA UART and
checks an 8 MiB NOR image. Direct SPI uses a separate sketch, flashrom and a
detached chip in a voltage-matched fixture. See docs/vizio/m260va before wiring.

Use --ota on a running Diamond device to stage signed apps and their shared
dependencies over LAN or paired USB Debug. Use --list for names, or --help for
all update options. A standalone package can use --source DIR to select the
signed app update directory. For example, run flash j36-ultra --ota xbox virtua.
Run flash j36-ultra --ota dashboard separately for the signed dashboard
and kernel update. LK remains a separate host operation.

Apps use build/package/arm/apps.img with apps.img.sha256 or the signed
update/full/apps.ctw index (legacy update/apps.ctw also works). They can be
flashed before any board package is built. Select another apps directory with
--package DIR. J36 apps larger than 1200 MiB require a verified apps.img,
reject --image and overwrite stock cache and userdata. Install the matching
Diamond boot and LK before the first reboot. J36 diamond writes BOOTIMG only.
J36 ram64 and dram require --image FILE with its matching FILE.sha256.
They replace BOOTIMG only and verify before reboot. USB auto-start
requires a matching RAM64 LK already installed.

Other images default to build/package/arm/<board>. Use --package DIR to select another.
--image FILE replaces just the selected image and can differ from the package
checksum. The package still supplies the loader, layout and matching boot image
for sealed Pixi 7 apps. Relative paths start in the current working directory.
Use --verify to check the complete installed image after writing diamond,
apps or splash. By default these commands skip post-write verification.
J36 and Pixi 7 use saved SHA-256 hashes to skip unchanged 1 MiB blocks.
Only verified writes save new hashes. Splash uses its live backup.
J36 and Pixi check all requested inputs, ask once, then wait for a device.
Use --yes to skip typing FLASH. Ctrl+C cancels waiting. Start the command before
connecting the powered-off J36 or entering Qualcomm EDL. Reboot is disabled by
default. Use --reboot on the last image to request normal boot after the write
and any requested verification. Otherwise power on manually after all writes.
--dry-run never opens USB; list returns immediately. A failed write is not retried.
--no-pre-read skips the J36 diamond/apps block comparison. The metadata
lookup still runs to invalidate saved hashes before writing.
Device and layout checks always run.
--device-digest enables verification on Pixi 7 diamond/apps using target SHA-256.
Unsupported responses fall back to readback. A digest mismatch stops the flash.
On J36 and Pixi, standalone --reboot allows --device and --dry-run. No firmware package or FLASH confirmation is needed. Release
boot-mode buttons first. Alcatel uses EDL and its bundled signed programmer;
J36 uses a permitted MT6592 BROM/preloader session or the reboot-capable resident
MVIIFlash loader. Older resident loaders are refused without a BROM reset.
Both board profiles currently use ARM32 packages.
Alcatel diagnostic uses the separate alcatel-pixi7-diagnostic package, writes
only the BOOT image prefix and preserves its final 2 MiB of persistent logs.
J36 LK and Pixi splash writes require a complete original partition backup.
Alcatel splash requires the inspected OEM aboot; it never writes aboot. J36 lk (alias splash)
installs diamond-lk.img in UBOOT only after a live named PMT confirms its location.
Reference scatter offsets alone cannot authorize a J36 splash write.
On macOS, connect only one J36; its native USB path uses unique-device selection.`)
}

func canonicalBoard(value string) string {
	if value == "alcatel-9006w" {
		return "alcatel-pixi7"
	}
	return value
}

func parseBoardOptions(args []string) (boardOptions, error) {
	o := boardOptions{device: "auto"}
	var positional []string
	seen := map[string]bool{}
	for i := 0; i < len(args); i++ {
		a := args[i]
		if a == "--help" || a == "-h" {
			o.help = true
			continue
		}
		if strings.HasPrefix(a, "-") {
			name, value, hasValue := strings.Cut(strings.TrimPrefix(a, "--"), "=")
			if seen[name] {
				return o, fmt.Errorf("duplicate option --%s", name)
			}
			seen[name] = true
			switch name {
			case "dry-run", "yes", "reboot", "verify", "no-pre-read", "device-digest":
				if hasValue {
					return o, fmt.Errorf("--%s does not take a value", name)
				}
				if name == "yes" {
					o.yes = true
				} else if name == "reboot" {
					o.reboot = true
				} else if name == "verify" {
					o.verify = true
				} else if name == "no-pre-read" {
					o.noPreRead = true
				} else if name == "device-digest" {
					o.deviceDigest = true
				} else {
					o.dryRun = true
				}
			case "device", "package", "image":
				if !hasValue {
					i++
					if i == len(args) {
						return o, fmt.Errorf("--%s needs a value", name)
					}
					value = args[i]
				}
				if strings.TrimSpace(value) == "" || strings.HasPrefix(value, "--") {
					return o, fmt.Errorf("--%s needs a value", name)
				}
				switch name {
				case "device":
					o.device = value
				case "package":
					o.packageDir = value
				case "image":
					o.imagePath = value
				}
			default:
				return o, fmt.Errorf("unsupported option %q; use flash --help", a)
			}
		} else {
			positional = append(positional, a)
		}
	}
	if o.help || len(args) == 0 {
		o.help = true
		return o, nil
	}
	if len(positional) > 0 && positional[0] == "list" {
		if len(positional) > 2 || len(seen) != 0 {
			return o, errors.New("usage: flash list [j36-ultra|alcatel-pixi7]")
		}
		o.action = "list"
		if len(positional) == 2 {
			o.board = canonicalBoard(positional[1])
		}
	} else {
		if len(positional) == 1 {
			o.board, o.action = canonicalBoard(positional[0]), "all"
			// Keep the established reboot-only command. Install flags (including
			// --yes) or an explicit 'all' always select an image operation.
			if o.reboot && !o.yes && !o.verify && !o.deviceDigest && !o.noPreRead && o.packageDir == "" {
				o.action = "reboot"
			}
		} else if len(positional) != 2 {
			return o, errors.New("usage: flash <board> [all|diamond|apps|splash] [--verify] [--image FILE] [--yes] [--reboot] [--device ID] [--package DIR] [--dry-run]; see flash --help for Alcatel diagnostic")
		} else {
			o.board, o.action = canonicalBoard(positional[0]), positional[1]
			if o.board == "j36-ultra" && (o.action == "ram64" || o.action == "dram") {
				if err := requireWorkerImage(o.action, o); err != nil {
					return o, err
				}
				// Use the canonical boot target for snapshot, hash list and MTK transport.
				o.worker, o.action, o.verify = o.action, "diamond", true
			}
			if o.board == "j36-ultra" && o.action == "lk" {
				o.action = "splash" // same image, PMT check and backup
			}
			if o.action == "reboot" {
				return o, errors.New("usage: flash <board> --reboot (no image action)")
			}
		}
	}
	if o.board != "j36-ultra" && o.board != "alcatel-pixi7" && !(o.action == "list" && o.board == "") {
		return o, fmt.Errorf("unsupported board %q; use j36-ultra or alcatel-pixi7", o.board)
	}
	if o.action != "list" && o.action != "reboot" && o.action != "all" && o.action != "diamond" && o.action != "apps" && o.action != "splash" && !(o.action == "diagnostic" && o.board == "alcatel-pixi7") {
		return o, fmt.Errorf("unsupported action %q; use all, diamond, apps, splash or Alcatel diagnostic", o.action)
	}
	if o.imagePath != "" && o.action != "diamond" && o.action != "apps" && o.action != "splash" {
		return o, errors.New("--image only applies to diamond, apps or splash")
	}
	if o.verify && o.action != "all" && o.action != "diamond" && o.action != "apps" && o.action != "splash" {
		return o, errors.New("--verify only applies to all, diamond, apps or splash")
	}
	if o.deviceDigest && (o.board != "alcatel-pixi7" || (o.action != "all" && o.action != "diamond" && o.action != "apps")) {
		return o, errors.New("--device-digest only applies to Pixi 7 diamond/apps writes")
	}
	if o.noPreRead && (o.board != "j36-ultra" || (o.action != "all" && o.action != "diamond" && o.action != "apps")) {
		return o, errors.New("--no-pre-read only applies to J36 diamond/apps writes")
	}
	if runtime.GOOS == "darwin" && o.board == "j36-ultra" && o.device != "auto" {
		return o, errors.New("J36 on macOS uses unique USB selection; connect only one J36 and omit --device")
	}
	return o, nil
}

func runBoardFlash(args []string, in io.Reader, out, stderr io.Writer) error {
	// Never pass a display converter to a storage or handheld updater.
	if len(args) > 0 && args[0] == "gsv1201s" {
		return runBoardPython("gsv1201s", args[1:], in, out, stderr)
	}
	if len(args) >= 2 && args[0] == "list" && args[1] == "gsv1201s" {
		return runBoardPython("gsv1201s", append([]string{"probe"}, args[2:]...), in, out, stderr)
	}
	// Route updates before board-specific commands, including the J13 flasher.
	// A missing helper or invalid selection must never enter the image path.
	if len(args) >= 2 && args[1] == "--update" {
		return fmt.Errorf("use flash %s --ota for signed updates", args[0])
	}
	if len(args) >= 2 && args[1] == "--ota" {
		board := canonicalBoard(args[0])
		switch board {
		case "j36-ultra", "alcatel-pixi7", "joinet-j13":
			return runBoardPython("app-update", append([]string{board}, args[2:]...), in, out, stderr)
		default:
			return fmt.Errorf("app updates are unavailable for board %q", board)
		}
	}
	if len(args) == 0 || (len(args) == 1 && (args[0] == "gui" || args[0] == "--gui")) {
		return runBoardPython("common", nil, in, out, stderr)
	}
	if len(args) == 2 && (args[1] == "gui" || args[1] == "--gui") {
		board := canonicalBoard(args[0])
		if board == "vizio-m260va" {
			board = "vizio-m260va-mx"
		}
		switch board {
		case "alcatel-pixi7", "j36-ultra", "joinet-j13", "vizio-m260va-mx":
			return runBoardPython("common", []string{board}, in, out, stderr)
		default:
			return fmt.Errorf("unknown flash board %q", board)
		}
	}
	if len(args) == 2 && args[0] == "list" && (args[1] == "vizio-m260va-mx" || args[1] == "vizio-m260va") {
		args = []string{"vizio-m260va-mx", "ports"}
	}
	if len(args) != 0 && (args[0] == "vizio-m260va-mx" || args[0] == "vizio-m260va") {
		return runBoardPython("vizio-m260va-mx", args[1:], in, out, stderr)
	}
	if len(args) != 0 && args[0] == "joinet-j13" {
		return runBoardPython("joinet-j13", args[1:], in, out, stderr)
	}
	if len(args) > 0 && strings.HasPrefix(args[0], "_capture-") {
		return runBoardCapture(args, in, out, stderr)
	}
	o, err := parseBoardOptions(args)
	if err != nil {
		return err
	}
	if o.help {
		printBoardHelp(out)
		return nil
	}
	ctx, cancel := signal.NotifyContext(context.Background(), os.Interrupt)
	defer cancel()
	if o.action == "list" {
		return listBoardDevices(ctx, o.board, out, defaultBoardServices())
	}
	root, err := findBoardRoot()
	if err != nil && o.packageDir == "" && !(o.action == "reboot" && (o.board == "j36-ultra" || o.dryRun)) {
		return err
	}
	return executeBoardCommand(ctx, root, o, in, out, defaultBoardServices())
}

func boardSupportRoot(exe string) string {
	dir := filepath.Dir(exe)
	if filepath.Base(dir) == "MacOS" && filepath.Base(filepath.Dir(dir)) == "Contents" {
		dir = filepath.Join(filepath.Dir(dir), "Resources")
	}
	return filepath.Join(dir, "support", "device")
}

func runBoardPython(board string, args []string, in io.Reader, out, stderr io.Writer) error {
	exe, err := os.Executable()
	if err != nil {
		return err
	}
	script := filepath.Join(boardSupportRoot(exe), board, "flash.py")
	if board == "common" {
		script = filepath.Join(filepath.Dir(script), "flash_gui.py")
		args = append([]string{exe}, args...)
	} else if board == "app-update" {
		script = filepath.Join(boardSupportRoot(exe), "common", "app_update.py")
	}
	if !regularBoardMarker(script) {
		return fmt.Errorf("missing %s support files next to flash, run make tools or use a complete platform package", board)
	}
	python := os.Getenv("PYTHON")
	if python == "" {
		python = "python3"
		if runtime.GOOS == "windows" {
			python = "python"
		}
	}
	cmd := exec.Command(python, append([]string{"-B", script}, args...)...)
	cmd.Stdin, cmd.Stdout, cmd.Stderr = in, out, stderr
	if root, err := findBoardRoot(); err == nil {
		cmd.Env = append(os.Environ(), "DIAMOND_FLASH_ROOT="+root)
	}
	return cmd.Run()
}

func findBoardRoot() (string, error) {
	executable, err := os.Executable()
	if err != nil {
		return "", err
	}
	if real, err := filepath.EvalSymlinks(executable); err == nil {
		executable = real
	}
	cwd, _ := os.Getwd()
	// A copied launcher never selects a different checkout merely because
	// the caller happened to stand in that checkout's directory.
	for _, start := range []string{filepath.Dir(executable), cwd} {
		for dir := start; dir != ""; dir = filepath.Dir(dir) {
			if info, statErr := os.Stat(filepath.Join(dir, "build/package/arm")); statErr == nil && info.IsDir() {
				return dir, nil
			}
			if regularBoardMarker(filepath.Join(dir, "device/common/build.py")) && regularBoardMarker(filepath.Join(dir, "tools/go.mod")) {
				return dir, nil
			}
			if filepath.Dir(dir) == dir {
				break
			}
		}
	}
	return "", errors.New("cannot find the Diamond checkout; run its ./flash launcher or keep flash in build/package/tools")
}
func regularBoardMarker(path string) bool {
	info, err := os.Stat(path)
	return err == nil && info.Mode().IsRegular()
}

func listBoardDevices(ctx context.Context, board string, out io.Writer, svc boardServices) error {
	if board == "" || board == "j36-ultra" {
		devices, err := svc.listMTK()
		if err != nil {
			return err
		}
		if len(devices) == 0 {
			fmt.Fprintln(out, "J36 download mode: no matching device")
		}
		for _, d := range devices {
			fmt.Fprintf(out, "j36-ultra  %s  %s\n", d.ID, d.Description)
		}
	}
	if board == "" || board == "alcatel-pixi7" {
		devices, err := svc.listQDL(ctx)
		if err != nil {
			return err
		}
		if len(devices) == 0 {
			fmt.Fprintln(out, "Qualcomm EDL: no matching device")
		}
		for _, d := range devices {
			fmt.Fprintf(out, "Qualcomm EDL  %s  USB %04x:%04x serial=%q\n", d.ID, d.VendorID, d.ProductID, d.Serial)
		}
	}
	return nil
}

func prepareBoardInstall(root string, o boardOptions) ([]*boardFlashPlan, error) {
	if o.action != "all" {
		p, err := prepareBoardFlash(root, o)
		if err != nil {
			return nil, err
		}
		return []*boardFlashPlan{p}, nil
	}
	actions := []string{"splash", "diamond", "apps"}
	if o.board == "alcatel-pixi7" {
		actions = []string{"splash", "apps", "diamond"}
	}
	var plans []*boardFlashPlan
	for i, action := range actions {
		step := o
		step.action, step.reboot = action, o.reboot && i == len(actions)-1
		if action == "splash" {
			step.verify, step.deviceDigest, step.noPreRead = o.verifyWrite(), false, false
		}
		var p *boardFlashPlan
		var err error
		if i != 0 {
			// Respect boot pins on combined releases. Only split releases
			// obtain their independent shared image from the parent directory.
			step.packageDir = plans[0].directory
			if action == "apps" && plans[0].release.Role == "board-only" {
				if o.board == "alcatel-pixi7" {
					return nil, errors.New("the Pixi 7 board-only package lacks the apps runtime; run make alcatel-pixi7 WITH_APPS=1 -j16")
				}
				step.packageDir = filepath.Dir(step.packageDir)
				p, err = prepareSharedApps(root, step, plans[0])
			}
		}
		if p == nil && err == nil {
			p, err = prepareBoardFlash(root, step)
		}
		if err != nil {
			return nil, fmt.Errorf("full install, %s: %w", action, err)
		}
		if i != 0 {
			first := plans[0]
			if first.release.Loader != p.release.Loader {
				return nil, errors.New("incompatible programmers in full install; rebuild the tools and board together")
			}
			if p.release.Role != "shared-apps" && first.files[filepath.Join(first.directory, "release.json")] != p.files[filepath.Join(p.directory, "release.json")] {
				return nil, errors.New("board release changed during preflight")
			}
		}
		plans = append(plans, p)
	}
	return plans, nil
}

func printBoardPlan(out io.Writer, plan *boardFlashPlan, full bool) {
	o := plan.options
	if o.worker != "" {
		fmt.Fprintf(out, "J36 %s worker. USB auto-start requires RAM64 LK. UBOOT is unchanged.\n", o.worker)
	}
	reboot := "disabled"
	if o.reboot {
		reboot = "enabled after successful write (--reboot)"
		if o.verifyWrite() {
			reboot = "enabled after successful verification (--reboot)"
		}
	}
	fmt.Fprintf(out, "Board: %s\nImage: %s (%d bytes)\nDestination: %s (%s)\nSHA-256: %s\nAutomatic reboot: %s\n", o.board, plan.image, plan.bytes, plan.selected.Partition, o.action, plan.imageHash, reboot)
	if o.verifyWrite() {
		fmt.Fprintln(out, "Post-write verification: enabled")
	} else {
		fmt.Fprintln(out, "Post-write verification: disabled (use --verify to enable)")
	}
	if plan.expandedJ36Apps() {
		fmt.Fprintln(out, "WARNING: J36 Diamond apps overwrite stock CACHE and USERDATA without backup. The partition table is unchanged. Install matching Diamond boot and LK before the first reboot.")
	}
	if !full && o.board == "j36-ultra" && o.action == "diamond" && o.worker == "" {
		fmt.Fprintln(out, "J36 diamond writes BOOTIMG only. UBOOT is unchanged. For apps larger than 1200 MiB, install the matching Diamond LK (flash j36-ultra lk --verify) before rebooting.")
	}
	if o.imagePath != "" && plan.imageHash != plan.release.Images[o.action].SHA256 {
		fmt.Fprintf(out, "Warning: --image differs from the %s image in %s. Check the SHA-256 above before flashing.\n", o.action, plan.directory)
	}
	fmt.Fprintf(out, "Automatic plan: %d SHA-256 blocks (1 MiB each, final block may be shorter).\n", len(plan.manifest.Blocks))
	if o.noPreRead {
		fmt.Fprintln(out, "Full image selected. Any existing Diamond hash list will be invalidated.")
	} else if slot, ok := plan.hashListSlot(); ok {
		fmt.Fprintf(out, "Hash list: %s sector %d (%d bytes). Reuse matching blocks if present. New hashes require verification.\n", plan.selected.Partition, slot.sector, slot.length)
	} else if o.action == "splash" {
		fmt.Fprintln(out, "The original partition backup will supply the comparison hashes.")
	} else {
		fmt.Fprintln(out, "Full image selected. No hash list will be stored.")
	}
}

func executeBoardCommand(ctx context.Context, root string, o boardOptions, in io.Reader, out io.Writer, svc boardServices) error {
	if o.action == "reboot" {
		return executeBoardReboot(ctx, root, o, out, svc)
	}
	plans, err := prepareBoardInstall(root, o)
	if err != nil {
		return err
	}
	if o.action == "all" {
		order := "LK (UBOOT), Diamond, apps"
		if o.board == "alcatel-pixi7" {
			order = "splash, apps, Diamond"
		}
		fmt.Fprintf(out, "Full install on %s: %s. A failure stops the install without rollback.\n", o.board, order)
	}
	for _, plan := range plans {
		printBoardPlan(out, plan, o.action == "all")
	}
	if o.dryRun {
		fmt.Fprintln(out, "Dry run passed. No device was opened or modified.")
		return nil
	}
	if !o.yes {
		fmt.Fprintf(out, "Type FLASH to write %s on %s (before connecting the device): ", o.action, o.board)
		if err := confirmBoardWrite(ctx, in); err != nil {
			return err
		}
	}
	if err := ctx.Err(); err != nil {
		return err
	}
	fmt.Fprintln(out, "Preparing verified image and loader; wait for the Waiting message before connecting.")
	for i, plan := range plans {
		if err := plan.revalidate(); err != nil {
			return fmt.Errorf("package changed after preflight: %w", err)
		}
		snapshot, cleanup, err := plan.snapshot()
		if err != nil {
			return err
		}
		defer cleanup()
		plans[i] = snapshot
	}
	if o.board == "alcatel-pixi7" {
		if err := waitAndWriteBoardQualcomm(ctx, plans, out, svc); err != nil {
			return err
		}
	} else if err := writeBoardMTK(ctx, plans, out, svc); err != nil {
		return err
	}
	if !o.verifyWrite() {
		fmt.Fprintln(out, "Flash completed. Post-write verification skipped.")
	} else if o.deviceDigest {
		fmt.Fprintln(out, "Flash and write verification completed.")
	} else {
		fmt.Fprintln(out, "Flash and readback verification completed.")
	}
	if o.reboot {
		fmt.Fprintln(out, "Reboot request acknowledged.")
	} else {
		fmt.Fprintln(out, "No reboot was requested. Power the device on manually after all desired writes.")
	}
	return nil
}

func confirmBoardWrite(ctx context.Context, in io.Reader) error {
	type result struct {
		line string
		err  error
	}
	read := make(chan result, 1)
	go func() {
		line, err := bufio.NewReader(in).ReadString('\n')
		read <- result{line, err}
	}()
	select {
	case <-ctx.Done():
		return ctx.Err()
	case r := <-read:
		if r.err != nil && !errors.Is(r.err, io.EOF) {
			return r.err
		}
		if strings.TrimSpace(r.line) != "FLASH" {
			return errors.New("confirmation did not match; no device was opened")
		}
		return nil
	}
}

func selectBoardMTK(devices []boardMTKDevice, selector string) (boardMTKDevice, error) {
	var matches []boardMTKDevice
	for _, d := range devices {
		if selector == "auto" || selector == "" || selector == d.ID {
			matches = append(matches, d)
		}
	}
	if len(matches) == 0 {
		return boardMTKDevice{}, errBoardDeviceAbsent
	}
	if len(matches) > 1 {
		return boardMTKDevice{}, errors.New("multiple J36 download interfaces; disconnect the others or select one with --device on Linux")
	}
	return matches[0], nil
}

func (p *boardFlashPlan) mtkConfig(device string) config {
	offset := j36UltraScatterBootImageOffset
	if p.options.action == "apps" {
		offset = j36AppsStart
	} else if p.options.action == "splash" {
		offset = j36UltraScatterLKOffset
	}
	return config{root: p.directory, target: "arm", image: p.image, backend: "mtk-serial", device: device,
		rawOffset: fmt.Sprintf("0x%x", offset), rawLength: "minimal", mtkFeedPart: "user", mtkFeedPayload: p.payload,
		mtkFeedReuse: true, mtkFeedResume: true, mtkFeedNoReset: true, mtkNoWriteRetry: true,
		mtkBoardPlan: p, mtkBoardReboot: p.options.reboot, mtkBoardSkipPreRead: p.options.noPreRead,
		mtkFeedReboot: false, mtkFeedRebootSet: true, yes: true}
}

func listBoardMTKDevices() ([]boardMTKDevice, error) {
	return listBoardMTKDevicesAt("")
}

func listBoardMTKDevicesAt(loaderPath string) ([]boardMTKDevice, error) {
	if devices, supported, err := listBoardMTKUSBDevices(loaderPath); supported || err != nil {
		return devices, err
	}
	if runtime.GOOS != "linux" {
		return nil, errors.New("J36 requires a libusb-enabled macOS or Windows build, or Linux tty USB support")
	}
	devices, err := listLinuxBoardMTKDevices("/sys/class/tty", "/dev")
	if loaderPath == "" || err != nil {
		return devices, err
	}
	var matches []boardMTKDevice
	for _, d := range devices {
		if link := j36TTYLink(d.ID); link.loader && link.path == loaderPath {
			matches = append(matches, d)
		}
	}
	return matches, nil
}
func listLinuxBoardMTKDevices(sysRoot, devRoot string) ([]boardMTKDevice, error) {
	entries, err := os.ReadDir(sysRoot)
	if err != nil {
		return nil, err
	}
	var result []boardMTKDevice
	for _, entry := range entries {
		name := entry.Name()
		if !strings.HasPrefix(name, "ttyACM") && !strings.HasPrefix(name, "ttyUSB") {
			continue
		}
		path, err := filepath.EvalSymlinks(filepath.Join(sysRoot, name, "device"))
		if err != nil {
			continue
		}
		for dir := path; dir != "/" && dir != "."; dir = filepath.Dir(dir) {
			vendor, err := os.ReadFile(filepath.Join(dir, "idVendor"))
			if err != nil {
				continue
			}
			product, _ := os.ReadFile(filepath.Join(dir, "idProduct"))
			vid, pid := strings.TrimSpace(string(vendor)), strings.TrimSpace(string(product))
			usbPID, parseErr := strconv.ParseUint(pid, 16, 16)
			if parseErr == nil && strings.EqualFold(vid, "0e8d") && usbPID != 0x4d56 {
				result = append(result, boardMTKDevice{filepath.Join(devRoot, name), fmt.Sprintf("USB %s:%s", vid, pid), uint16(usbPID)})
			}
			break
		}
	}
	sort.Slice(result, func(i, j int) bool { return result[i].ID < result[j].ID })
	return result, nil
}

func readBoardFile(path string, max int64) ([]byte, os.FileInfo, error) {
	info, err := os.Lstat(path)
	if err != nil {
		return nil, nil, err
	}
	if !info.Mode().IsRegular() || info.Size() <= 0 || info.Size() > max {
		return nil, nil, fmt.Errorf("expected bounded regular file: %s", path)
	}
	data, err := os.ReadFile(path)
	if err != nil {
		return nil, nil, err
	}
	if int64(len(data)) != info.Size() {
		return nil, nil, fmt.Errorf("file changed while reading: %s", path)
	}
	return data, info, nil
}
func validBoardSHA(s string) bool {
	b, err := hex.DecodeString(s)
	return err == nil && len(b) == 32 && s == strings.ToLower(s)
}
func hashBoardFile(path string, max uint64) (string, os.FileInfo, error) {
	info, err := os.Lstat(path)
	if err != nil {
		return "", nil, err
	}
	if !info.Mode().IsRegular() || info.Size() <= 0 || uint64(info.Size()) > max {
		return "", nil, fmt.Errorf("expected nonempty regular file within %d bytes: %s", max, path)
	}
	f, err := os.Open(path)
	if err != nil {
		return "", nil, err
	}
	defer f.Close()
	actual, err := f.Stat()
	if err != nil {
		return "", nil, err
	}
	if !os.SameFile(info, actual) {
		return "", nil, fmt.Errorf("file changed while opening: %s", path)
	}
	h := sha256.New()
	n, err := io.Copy(h, io.LimitReader(f, int64(max)+1))
	if err != nil {
		return "", nil, err
	}
	if n != info.Size() {
		return "", nil, fmt.Errorf("file changed while hashing: %s", path)
	}
	return hex.EncodeToString(h.Sum(nil)), info, nil
}
func readBoardInventory(dir string) (map[string]string, error) {
	data, _, err := readBoardFile(filepath.Join(dir, "SHA256SUMS"), boardMetadataLimit)
	if err != nil {
		return nil, err
	}
	result := map[string]string{}
	for _, line := range strings.Split(strings.TrimSuffix(string(data), "\n"), "\n") {
		sum, name, ok := strings.Cut(line, "  ")
		if !ok || !validBoardSHA(sum) || name == "" || filepath.IsAbs(name) || filepath.ToSlash(filepath.Clean(name)) != name || strings.Contains(name, "\\") || strings.HasPrefix(name, "../") || name == ".." || strings.ContainsAny(name, "\r\n\x00") {
			return nil, errors.New("invalid package SHA256SUMS entry")
		}
		if _, exists := result[name]; exists {
			return nil, fmt.Errorf("duplicate checksum entry: %s", name)
		}
		result[name] = sum
	}
	return result, nil
}
func (p *boardFlashPlan) requireFile(inventory map[string]string, name string, max uint64) (string, os.FileInfo, error) {
	expected, ok := inventory[name]
	if !ok {
		return "", nil, fmt.Errorf("package has no checksum for %s; rebuild with make %s", name, p.options.board)
	}
	if filepath.Base(name) != name {
		return "", nil, errors.New("board package inputs must be flat files")
	}
	path := filepath.Join(p.directory, name)
	digest, info, err := hashBoardFile(path, max)
	if err != nil {
		return "", nil, err
	}
	if digest != expected {
		return "", nil, fmt.Errorf("package checksum mismatch: %s", name)
	}
	p.files[path] = digest
	return path, info, nil
}

func (p *boardFlashPlan) selectImage(inventory map[string]string) error {
	action := p.options.action
	var ok bool
	p.selected, ok = p.release.Images[action]
	if !ok {
		return fmt.Errorf("package has no %s image", action)
	}
	p.capacity = p.selected.PartitionSectors * 512
	limit := p.release.imageLimit(action)
	var err error
	if p.options.imagePath == "" {
		if p.selected.SizeBytes > limit {
			return fmt.Errorf("%s image is %d bytes, exceeding the %d-byte %s partition", action, p.selected.SizeBytes, limit, p.selected.Partition)
		}
		_, local := inventory[sharedAppsName]
		if action == "apps" && p.selected.Filename == sharedAppsName && !local {
			// release.json is checksummed locally. Only a standard architecture
			// directory may reference its shared image, never a manifest path.
			parent := filepath.Dir(p.directory)
			if filepath.Base(parent) != p.release.KernelArch || filepath.Base(p.directory) != p.release.Board {
				return errors.New("shared apps.img requires an architecture/board package")
			}
			p.image = filepath.Join(parent, sharedAppsName)
			p.files[p.image], p.imageInfo, err = hashBoardFile(p.image, limit)
		} else {
			p.image, p.imageInfo, err = p.requireFile(inventory, p.selected.Filename, limit)
		}
		if err != nil {
			return err
		}
		if uint64(p.imageInfo.Size()) != p.selected.SizeBytes || p.files[p.image] != p.selected.SHA256 {
			return errors.New("selected image does not match release.json")
		}
	} else {
		// Only the source bytes change. Keep the release's partition and
		// canonical snapshot filename for both transport backends.
		p.image, err = filepath.Abs(p.options.imagePath)
		if err != nil {
			return err
		}
		p.selected.SHA256, p.imageInfo, err = hashBoardFile(p.image, limit)
		if err != nil {
			return fmt.Errorf("--image: %w", err)
		}
		p.selected.SizeBytes = uint64(p.imageInfo.Size())
		p.files[p.image] = p.selected.SHA256
	}
	p.bytes, p.imageHash = p.selected.SizeBytes, p.selected.SHA256
	return nil
}

func (p *boardFlashPlan) revalidate() error {
	for path, expected := range p.files {
		digest, _, err := hashBoardFile(path, 2*1024*1024*1024)
		if err != nil {
			return err
		}
		if digest != expected {
			return fmt.Errorf("%s changed", filepath.Base(path))
		}
	}
	if p.qualcomm != nil {
		return p.qualcomm.Validate()
	}
	return nil
}
func prepareBoardFlash(root string, o boardOptions) (*boardFlashPlan, error) {
	if o.worker != "" {
		return prepareRAM64(root, o)
	}
	if o.action == "apps" {
		if p, err := prepareSharedApps(root, o, nil); err != nil || p != nil {
			return p, err
		}
	}
	dir := o.packageDir
	if dir == "" {
		dir = filepath.Join(root, "build/package/arm", o.board)
		if o.action == "diagnostic" {
			dir += "-diagnostic"
		}
	}
	dir, err := filepath.Abs(dir)
	if err != nil {
		return nil, err
	}
	dir, err = filepath.EvalSymlinks(dir)
	if err != nil {
		target := o.board
		if o.action == "diagnostic" {
			target = "alcatel-diagnostic"
		}
		return nil, fmt.Errorf("package is unavailable; run make %s: %w", target, err)
	}
	info, err := os.Stat(dir)
	if err != nil || !info.IsDir() {
		return nil, errors.New("--package must be a directory")
	}
	inventory, err := readBoardInventory(dir)
	if err != nil {
		return nil, err
	}
	backupRoot := root
	if backupRoot == "" {
		backupRoot = filepath.Dir(dir)
	}
	p := &boardFlashPlan{options: o, root: root, directory: dir, files: map[string]string{},
		backupBase: filepath.Join(backupRoot, "firmware", "backups", o.board)}
	invHash, _, err := hashBoardFile(filepath.Join(dir, "SHA256SUMS"), boardMetadataLimit)
	if err != nil {
		return nil, err
	}
	p.files[filepath.Join(dir, "SHA256SUMS")] = invHash
	receipt, _, err := p.requireFile(inventory, "release.json", boardMetadataLimit)
	if err != nil {
		return nil, err
	}
	data, _, err := readBoardFile(receipt, boardMetadataLimit)
	if err != nil {
		return nil, err
	}
	if err := json.Unmarshal(data, &p.release); err != nil {
		return nil, fmt.Errorf("invalid release manifest: %w", err)
	}
	if err := validateBoardRelease(p.release, o.board); err != nil {
		return nil, err
	}
	if (o.action == "diagnostic") != (p.release.Role == "diagnostic") {
		return nil, errors.New("diagnostic packages require the diagnostic action; normal Diamond/apps packages cannot be substituted")
	}
	if err := p.selectImage(inventory); err != nil {
		return nil, err
	}
	if o.action == "apps" {
		if err := p.validateApps(inventory); err != nil {
			return nil, err
		}
	} else if o.action == "splash" {
		if err := validateBoardSplash(p.image, p.bytes, o.board); err != nil {
			return nil, err
		}
	} else if err := validateBoardBoot(p.image, p.bytes, o.board); err != nil {
		return nil, err
	}
	if o.action == "diagnostic" {
		if err := validateDiagnosticBootComponents(p.image, p.release); err != nil {
			return nil, err
		}
	}
	loader, _, err := p.requireFile(inventory, p.release.Loader.Filename, 16*1024*1024)
	if err != nil {
		return nil, err
	}
	if p.files[loader] != p.release.Loader.SHA256 {
		return nil, errors.New("loader does not match release.json")
	}
	return p.finishPlan(loader)
}

func (p *boardFlashPlan) finishPlan(loader string) (*boardFlashPlan, error) {
	o := p.options
	if o.board == "j36-ultra" {
		p.payload = loader
		cfg := p.mtkConfig("auto")
		if _, err := loadMTKFeedPayload(cfg); err != nil {
			return nil, fmt.Errorf("package payload: %w", err)
		}
		if err := validateJ36StockScatterFeedTarget(cfg, p.selected.Filename, p.selected.StartSector*512, p.bytes); err != nil {
			return nil, err
		}
	} else {
		p.programmer = loader
		if err := qdl.ValidateProgrammer(loader); err != nil {
			return nil, err
		}
	}
	image, err := os.Open(p.image)
	if err != nil {
		return nil, err
	}
	defer image.Close()
	p.manifest, err = imageplan.Hash(image, p.bytes)
	if err != nil {
		return nil, err
	}
	if hex.EncodeToString(p.manifest.Digest[:]) != p.imageHash {
		return nil, errors.New("image SHA-256 mismatch during automatic planning")
	}
	return p, nil
}

// Apply the same writable extent to packaged images and explicit --image files.
func (r *boardRelease) imageLimit(action string) uint64 {
	capacity := r.Images[action].PartitionSectors * 512
	if action == "apps" {
		return min(capacity, 2<<30)
	}
	if action == "diamond" || action == "diagnostic" {
		if capacity <= r.ReservedBootTailBytes {
			return 0
		}
		capacity -= r.ReservedBootTailBytes
	}
	return min(capacity, 256<<20)
}

func validateBoardRelease(r boardRelease, board string) error {
	if r.Schema != "diamond.flash-package.v1" || r.Board != board || r.Architecture != 32 || r.KernelArch != "arm" || r.KernelOnly == nil || *r.KernelOnly {
		return errors.New("release.json is not an ARM32 package for the selected board; rebuild the board target")
	}
	if r.ReservedBootTailBytes != 0 && (board != "alcatel-pixi7" || r.ReservedBootTailBytes != alcatelBootLogTailBytes) {
		return errors.New("unsupported reserved BOOT tail geometry")
	}
	actions := []string{"diamond", "apps"}
	if r.Role == "diagnostic" {
		if board != "alcatel-pixi7" || r.ReservedBootTailBytes != alcatelBootLogTailBytes || r.Kernel.Origin != "captured-stock" || r.Kernel.StockBootSHA256 != alcatelStockBootSHA256 || !validBoardSHA(r.Kernel.ImageSHA256) || !validBoardSHA(r.Kernel.DeviceTreeSHA256) {
			return errors.New("diagnostic release lacks the validated original stock kernel or protected BOOT log tail")
		}
		actions = []string{"diagnostic"}
	} else {
		if r.Role == "board-only" && (board == "j36-ultra" || board == "alcatel-pixi7") {
			actions = []string{"diamond", "splash"}
		} else if r.Role != "" && r.Role != "diamond" {
			return errors.New("unsupported release role")
		}
		commit, err := hex.DecodeString(r.Kernel.Commit)
		if err != nil || len(commit) != 20 || r.Kernel.URL == "" || r.Kernel.Branch == "" || r.Kernel.Version == "" {
			return errors.New("release kernel provenance is incomplete")
		}
		if _, ok := r.Images["splash"]; ok && r.Role != "board-only" {
			actions = append(actions, "splash")
		}
	}
	if len(r.Images) != len(actions) {
		return errors.New("release must contain exactly the image records required by its role")
	}
	names := namesForApps(r.Images["apps"].Filename)
	for _, action := range actions {
		image, ok := r.Images[action]
		if !ok {
			return fmt.Errorf("release has no %s image record", action)
		}
		name := "boot.img"
		if action == "apps" {
			name = names.apps
			if image.Filename == sharedAppsName {
				name = sharedAppsName
			}
		} else if action == "splash" {
			name = "splash.img"
			if board == "j36-ultra" {
				name = names.lk
			}
		}
		if image.Filename != name || !validBoardSHA(image.SHA256) || image.SizeBytes == 0 || image.SizeBytes%512 != 0 || image.SectorSize != 512 || image.PhysicalPartition != 0 || image.PartitionSectors == 0 || image.PartitionSectors > ^uint64(0)/512 || image.StartSector > ^uint64(0)-image.PartitionSectors {
			return errors.New("invalid release image name, hash or partition bounds")
		}
		// A shared ARM image does not constrain an independent J36 boot or
		// LK update. The selected image is always bounded before hashing.
		sharedJ36 := board == "j36-ultra" && action == "apps" && name == sharedAppsName
		if limit := r.imageLimit(action); !sharedJ36 && image.SizeBytes > limit {
			return fmt.Errorf("%s image exceeds the writable limit of %d bytes", action, limit)
		}
		if action == "apps" && image.SizeBytes%(1024*1024) != 0 {
			return errors.New("apps image must be whole MiB")
		}
		if board == "j36-ultra" {
			offset, capacity, partition := j36UltraScatterBootImageOffset, j36UltraScatterBootImageSize, "BOOTIMG"
			if action == "apps" {
				offset, capacity, partition = j36AppsStart, j36AppsSize, "ANDROID"
				if sharedJ36 && image.SizeBytes > j36AppsSize && image.Partition == "DIAMOND_APPS" {
					capacity, partition = j36DiamondAppsSize, "DIAMOND_APPS"
				}
			} else if action == "splash" {
				offset, capacity, partition = j36UltraScatterLKOffset, j36UltraScatterLKSize, "UBOOT"
			}
			if image.StartSector != offset/512 || image.PartitionSectors != capacity/512 || image.Partition != partition {
				return errors.New("release does not match the verified J36 partition layout")
			}
		} else {
			partition := "boot"
			if action == "apps" {
				partition = "system"
			} else if action == "splash" {
				partition = "splash"
				if image.StartSector != alcatelSplashStart || image.PartitionSectors != alcatelSplashSectors || image.SizeBytes != alcatelSplashImageBytes {
					return errors.New("splash differs from the inspected 9006W raw splash profile")
				}
			}
			if image.Partition != partition || image.StartSector+image.PartitionSectors > r.Layout.DiskSectors {
				return errors.New("Alcatel release partition is invalid or outside its captured disk")
			}
		}
	}
	if !validBoardSHA(r.Loader.SHA256) {
		return errors.New("loader hash is missing")
	}
	if board == "j36-ultra" {
		if r.Loader.Filename != "MVIIFlash.bin" || r.Loader.Kind != "mvii-feed" {
			return errors.New("J36 release requires its MVII feed loader")
		}
	} else {
		if r.Loader.Filename != "prog_firehose.mbn" || r.Loader.Kind != "firehose" || r.Loader.SHA256 != alcatelProgrammerSHA256 {
			return errors.New("Alcatel release requires its matching recorded OEM programmer")
		}
		if r.Loader.ReadMode != "direct" && r.Loader.ReadMode != "standard" {
			return errors.New("Alcatel release must record standard or direct read framing")
		}
		if r.Layout.Validation != "" {
			if err := validateBoardDeviceModel(r); err != nil {
				return err
			}
		} else if r.Layout.Schema != "" || r.Layout.ModelID != "" || r.Layout.ProfileSHA != "" || len(r.Layout.Partitions) != 0 {
			return errors.New("Alcatel model layout lacks its validation mode")
		} else if r.Layout.DiskSectors < 34 || r.Layout.DiskGUID == "" {
			return errors.New("Alcatel captured disk identity is missing")
		}
		for _, g := range []boardGPTRecord{r.Layout.Primary, r.Layout.Backup} {
			if g.NumSectors == 0 || g.NumSectors > boardGPTLimit/512 || (r.Layout.Validation == "" && !validBoardSHA(g.SHA256)) || g.StartSector > r.Layout.DiskSectors || g.NumSectors > r.Layout.DiskSectors-g.StartSector {
				return errors.New("invalid captured GPT range or hash")
			}
		}
		if r.Layout.Primary.StartSector != 0 || r.Layout.Primary.NumSectors < 2 || r.Layout.Backup.StartSector+r.Layout.Backup.NumSectors != r.Layout.DiskSectors {
			return errors.New("captured GPT pair does not cover the disk headers")
		}
		if r.Role != "diagnostic" {
			a, b := r.Images["diamond"], r.Images["apps"]
			if a.StartSector < b.StartSector+b.PartitionSectors && b.StartSector < a.StartSector+a.PartitionSectors {
				return errors.New("Alcatel boot and apps partitions overlap")
			}
			if s, ok := r.Images["splash"]; ok {
				for _, other := range []boardImageRecord{a, b} {
					if s.StartSector < other.StartSector+other.PartitionSectors && other.StartSector < s.StartSector+s.PartitionSectors {
						return errors.New("Alcatel splash overlaps another image partition")
					}
				}
			}
		}
	}
	return nil
}

func validateBoardBoot(path string, size uint64, board string) error {
	if size%512 != 0 {
		return errors.New("boot image must be sector aligned")
	}
	f, err := os.Open(path)
	if err != nil {
		return err
	}
	defer f.Close()
	header := make([]byte, 48)
	if _, err := io.ReadFull(f, header); err != nil {
		return err
	}
	if string(header[:8]) != "ANDROID!" {
		return errors.New("expected an Android-format Diamond boot.img")
	}
	page := uint64(binary.LittleEndian.Uint32(header[36:40]))
	if page < 2048 || page > 16384 || page&(page-1) != 0 || (board == "j36-ultra" && page != 2048) {
		return errors.New("unexpected boot image page size")
	}
	total := page
	for _, offset := range []int{8, 16, 24, 40} {
		n := uint64(binary.LittleEndian.Uint32(header[offset : offset+4]))
		if (offset == 8 || offset == 16) && n == 0 {
			return errors.New("boot image is missing its kernel or ramdisk")
		}
		total += alignUp(n, page)
	}
	if total != size {
		return fmt.Errorf("boot header describes %d bytes but image has %d", total, size)
	}
	return nil
}

func readSharedAppsVersion(image io.Reader) (uint64, error) {
	var tag [1024]byte
	if _, err := io.ReadFull(image, tag[:]); err != nil {
		return 0, err
	}
	version := binary.LittleEndian.Uint64(tag[9:])
	if string(tag[:8]) != "DMAPP003" || tag[8] != 32 || version == 0 || string(tag[512:520]) == "DMPEND03" {
		return 0, errors.New("expected a complete, versioned ARM32 Diamond apps image")
	}
	return version, nil
}

func (p *boardFlashPlan) validateApps(inventory map[string]string) error {
	if p.bytes%(1024*1024) != 0 {
		return errors.New("apps image must have whole-MiB geometry")
	}
	expanded := p.options.board == "j36-ultra" && p.selected.Partition == "DIAMOND_APPS"
	if expanded {
		if p.options.imagePath != "" {
			return errors.New("expanded J36 apps do not accept --image overrides, use --package with verified apps.img")
		}
		if !p.expandedJ36Apps() || p.imageHash != p.release.Images["apps"].SHA256 {
			return errors.New("expanded J36 apps require a matching shared ARM32 image")
		}
	}
	if err := rejectRockchipImage(p.image); err != nil {
		return err
	}
	f, err := os.Open(p.image)
	if err != nil {
		return err
	}
	defer f.Close()
	sb := make([]byte, 1024)
	if _, err = f.ReadAt(sb, 1024); err != nil {
		return err
	}
	names := namesForApps(p.selected.Filename)
	if err := validateDiamondAppsSuperblock(sb, names.label); err != nil {
		return err
	}
	shift := binary.LittleEndian.Uint32(sb[24:28])
	if shift > 6 {
		return errors.New("unsupported ext4 block size")
	}
	blocks := uint64(binary.LittleEndian.Uint32(sb[4:8]))
	blocks |= uint64(binary.LittleEndian.Uint32(sb[336:340])) << 32
	if blocks == 0 || blocks > p.bytes/(1024<<shift) {
		return errors.New("apps filesystem size differs from its image")
	}
	if expanded || p.release.Role == "shared-apps" {
		if p.release.Role != "shared-apps" {
			// The standalone path already checked the marker in sharedAppsDigest.
			if _, err := readSharedAppsVersion(f); err != nil {
				return err
			}
		}
		// The shared image digest covers both ext4 and the appended tree.
		// No board boot image is required to verify these bytes.
		if shift != 2 || blocks < 2 || boardSealedAppsBytes(blocks) != p.bytes {
			return errors.New("shared apps image has inconsistent filesystem or hash tree size")
		}
		return nil
	}
	if blocks*(1024<<shift) == p.bytes {
		return nil // Original full-size ext4 image.
	}
	if p.options.board == "j36-ultra" && p.selected.Filename == sharedAppsName && shift == 2 {
		// The J36 manifest pins the digest of the entire sealed image,
		// including the hash tree and padding beyond the ext4 blocks.
		if p.imageHash != p.release.Images["apps"].SHA256 {
			return errors.New("shared ARM32 apps differ from the J36 release")
		}
		return nil
	}
	if p.options.board != "alcatel-pixi7" || shift != 2 {
		return errors.New("apps filesystem size differs from its image")
	}
	// Sealed Pixi7 images have a hash tree and zero MiB alignment padding
	// after ext4. Authenticate that trailer against the matching boot image,
	// not against a root hash supplied by the apps image itself.
	boot := p.release.Images["diamond"]
	bootPath, bootInfo, err := p.requireFile(inventory, boot.Filename, boot.PartitionSectors*512)
	if err != nil {
		return err
	}
	if uint64(bootInfo.Size()) != boot.SizeBytes || p.files[bootPath] != boot.SHA256 {
		return errors.New("matching boot image differs from release.json")
	}
	if err := validateBoardBoot(bootPath, boot.SizeBytes, p.options.board); err != nil {
		return err
	}
	config, err := boardReadVerityPin(bootPath, names.pin)
	if err != nil {
		return err
	}
	return boardVerifySealedApps(f, p.bytes, blocks, sb[104:120], p.selected.StartSector, p.selected.PartitionSectors, config)
}

// This decoder is shared by the private read-only capture adapter. It does
// not accept expressions, signed values or a user-selected storage geometry.
func parseBoardUint(value, name string) (uint64, error) {
	n, err := strconv.ParseUint(value, 0, 64)
	if err != nil {
		return 0, fmt.Errorf("invalid %s", name)
	}
	return n, nil
}
