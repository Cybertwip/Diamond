package main

import (
	"errors"
	"flag"
	"fmt"
	"io"
	"io/fs"
	"os"
	"os/exec"
	"os/signal"
	"path/filepath"
	"runtime"
	"strconv"
	"strings"
	"syscall"
	"time"
)

type config struct {
	root         string
	source       string
	imagePath    string
	imageSize    int64
	udcName      string
	gadgetName   string
	vid          string
	pid          string
	manufacturer string
	product      string
	serial       string
	readOnly     bool
	listUDCs     bool
	imageOnly    bool
}

func main() {
	if err := run(); err != nil {
		fmt.Fprintf(os.Stderr, "%s: %v\n", filepath.Base(os.Args[0]), err)
		os.Exit(1)
	}
}

func run() error {
	cfg, err := parseFlags()
	if err != nil {
		return err
	}

	if cfg.listUDCs {
		udcs, err := listUDCs()
		if err != nil {
			return err
		}
		printUDCs(udcs)
		return nil
	}

	if err := validateSource(cfg.source); err != nil {
		return err
	}

	// Calculate image size if not specified.
	if cfg.imageSize <= 0 {
		size, err := calculateImageSize(cfg.source)
		if err != nil {
			return err
		}
		cfg.imageSize = size
	}

	// Create or reuse the disk image.
	if err := ensureDiskImage(cfg); err != nil {
		return err
	}

	if cfg.imageOnly {
		fmt.Printf("Disk image ready at %s\n", cfg.imagePath)
		fmt.Println("Transfer this image to a Linux device with USB gadget support and run:")
		fmt.Printf("  sudo ./mvii-usb -image %s\n", filepath.Base(cfg.imagePath))
		return nil
	}

	// From here on we need Linux with ConfigFS and UDC support.
	if runtime.GOOS != "linux" {
		fmt.Println()
		fmt.Printf("USB gadget mode is only available on Linux with UDC hardware.\n")
		fmt.Printf("The disk image was created at %s\n", cfg.imagePath)
		fmt.Println("Transfer it to a Linux device (Raspberry Pi, BeagleBone, etc.) and run:")
		fmt.Printf("  sudo ./mvii-usb -image %s\n", filepath.Base(cfg.imagePath))
		return nil
	}

	// Auto-detect UDC if not specified.
	if cfg.udcName == "" {
		udc, err := autoDetectUDC()
		if err != nil {
			return err
		}
		cfg.udcName = udc
	}

	// Need root for ConfigFS.
	if os.Geteuid() != 0 {
		return rerunWithSudo()
	}

	// Set up the USB gadget.
	fmt.Printf("Setting up USB mass storage gadget on UDC %s...\n", cfg.udcName)
	if err := setupGadget(cfg); err != nil {
		return fmt.Errorf("gadget setup: %w", err)
	}

	fmt.Println()
	fmt.Printf("USB mass storage gadget is active.\n")
	fmt.Printf("  UDC:     %s\n", cfg.udcName)
	fmt.Printf("  Image:   %s\n", cfg.imagePath)
	fmt.Printf("  Size:    %s\n", humanBytes(uint64(cfg.imageSize)))
	if cfg.readOnly {
		fmt.Printf("  Mode:    read-only\n")
	} else {
		fmt.Printf("  Mode:    read-write\n")
	}
	fmt.Println()
	fmt.Println("Connect the USB cable to the target Intel machine.")
	fmt.Println("It should appear as a bootable USB drive.")
	fmt.Println("Press Ctrl+C to disconnect and clean up.")

	// Wait for signal.
	ch := make(chan os.Signal, 1)
	signal.Notify(ch, os.Interrupt, syscall.SIGTERM)
	<-ch

	fmt.Println()
	fmt.Println("Shutting down USB gadget...")
	if err := teardownGadget(cfg.gadgetName); err != nil {
		fmt.Fprintf(os.Stderr, "warning: gadget cleanup: %v\n", err)
	}
	fmt.Println("USB gadget disconnected.")
	return nil
}

// ---------------------------------------------------------------------------
// Flag parsing
// ---------------------------------------------------------------------------

func parseFlags() (config, error) {
	exe, err := os.Executable()
	if err != nil {
		return config{}, err
	}
	defaultRoot := filepath.Dir(exe)

	cfg := config{
		gadgetName:   "mvii",
		vid:          "0x1d6b",
		pid:          "0x0104",
		manufacturer: "PowerEngine",
		product:      "Minos VII Boot Drive",
		readOnly:     true,
	}

	flag.StringVar(&cfg.root, "root", defaultRoot, "Minos VII real-PC package root")
	flag.StringVar(&cfg.imagePath, "image", "", "path to the disk image file (default: <root>/mvii-usb.img)")
	flag.Int64Var(&cfg.imageSize, "size", 0, "disk image size in bytes; 0 means auto-calculate from source + padding")
	flag.StringVar(&cfg.udcName, "udc", "", "USB Device Controller name; auto-detected if empty")
	flag.BoolVar(&cfg.readOnly, "readonly", true, "present as read-only mass storage")
	flag.BoolVar(&cfg.listUDCs, "list", false, "list available USB Device Controllers and exit")
	flag.BoolVar(&cfg.imageOnly, "image-only", false, "create the disk image without activating gadget mode")
	flag.StringVar(&cfg.gadgetName, "gadget-name", cfg.gadgetName, "ConfigFS gadget name")
	flag.StringVar(&cfg.vid, "vid", cfg.vid, "USB Vendor ID (hex)")
	flag.StringVar(&cfg.pid, "pid", cfg.pid, "USB Product ID (hex)")
	flag.StringVar(&cfg.manufacturer, "manufacturer", cfg.manufacturer, "USB manufacturer string")
	flag.StringVar(&cfg.product, "product", cfg.product, "USB product string descriptor")
	flag.StringVar(&cfg.serial, "serial", "", "USB serial number; auto-generated if empty")
	flag.Parse()

	root, err := filepath.Abs(cfg.root)
	if err != nil {
		return config{}, err
	}
	cfg.root = root
	cfg.source = filepath.Join(root, "iso")

	if cfg.imagePath == "" {
		cfg.imagePath = filepath.Join(root, "mvii-usb.img")
	} else {
		cfg.imagePath, err = filepath.Abs(cfg.imagePath)
		if err != nil {
			return config{}, err
		}
	}

	if cfg.serial == "" {
		cfg.serial = fmt.Sprintf("MVII%d", time.Now().UnixNano()%1000000)
	}

	return cfg, nil
}

// ---------------------------------------------------------------------------
// Source validation
// ---------------------------------------------------------------------------

func validateSource(source string) error {
	required := []string{
		filepath.Join(source, "boot", "MinosVii.elf"),
		filepath.Join(source, "boot", "grub", "grub.cfg"),
	}
	for _, path := range required {
		if st, err := os.Stat(path); err != nil || st.IsDir() {
			return fmt.Errorf("missing boot package file %s; build mvii-x86_64-pc first or run mvii-prepare", path)
		}
	}
	return nil
}

// ---------------------------------------------------------------------------
// Image size calculation
// ---------------------------------------------------------------------------

func calculateImageSize(source string) (int64, error) {
	var totalBytes int64
	err := filepath.WalkDir(source, func(path string, entry fs.DirEntry, walkErr error) error {
		if walkErr != nil {
			return walkErr
		}
		if entry.IsDir() {
			return nil
		}
		info, err := entry.Info()
		if err != nil {
			return err
		}
		totalBytes += info.Size()
		return nil
	})
	if err != nil {
		return 0, fmt.Errorf("calculating source size: %w", err)
	}

	// Add generous padding: 64 MiB minimum plus 50% for FAT overhead and slack.
	const minPadding = 64 * 1024 * 1024
	padded := totalBytes + totalBytes/2
	if padded < totalBytes+minPadding {
		padded = totalBytes + minPadding
	}

	// Round up to the nearest MiB.
	const mib = 1024 * 1024
	padded = ((padded + mib - 1) / mib) * mib

	// Minimum image size 128 MiB for FAT32 compatibility.
	const minImageSize = 128 * mib
	if padded < minImageSize {
		padded = minImageSize
	}

	fmt.Printf("Source size: %s, image size: %s\n", humanBytes(uint64(totalBytes)), humanBytes(uint64(padded)))
	return padded, nil
}

// ---------------------------------------------------------------------------
// Disk image creation
// ---------------------------------------------------------------------------

func ensureDiskImage(cfg config) error {
	if st, err := os.Stat(cfg.imagePath); err == nil && !st.IsDir() {
		fmt.Printf("Reusing existing disk image %s (%s)\n", cfg.imagePath, humanBytes(uint64(st.Size())))
		return nil
	}

	fmt.Printf("Creating FAT32 disk image %s (%s)...\n", cfg.imagePath, humanBytes(uint64(cfg.imageSize)))

	switch runtime.GOOS {
	case "darwin":
		return createImageDarwin(cfg)
	case "linux":
		return createImageLinux(cfg)
	default:
		return fmt.Errorf("disk image creation is not implemented on %s", runtime.GOOS)
	}
}

func createImageDarwin(cfg config) error {
	// Create a temporary DMG, then convert to raw image.
	dmgPath := cfg.imagePath + ".dmg"
	defer os.Remove(dmgPath)

	sizeStr := fmt.Sprintf("%dm", cfg.imageSize/(1024*1024))

	// Create blank FAT32 DMG.
	cmd := exec.Command("hdiutil", "create",
		"-size", sizeStr,
		"-fs", "MS-DOS FAT32",
		"-volname", "MINOSVII",
		"-layout", "NONE",
		"-o", dmgPath)
	cmd.Stdout = os.Stdout
	cmd.Stderr = os.Stderr
	if err := cmd.Run(); err != nil {
		return fmt.Errorf("hdiutil create: %w", err)
	}

	// Attach the DMG.
	attachOut, err := exec.Command("hdiutil", "attach", dmgPath, "-nobrowse", "-noverify").CombinedOutput()
	if err != nil {
		return fmt.Errorf("hdiutil attach: %w\n%s", err, strings.TrimSpace(string(attachOut)))
	}

	// Parse mount point from hdiutil output.
	mountPoint := parseDarwinMountPoint(string(attachOut))
	if mountPoint == "" {
		return errors.New("could not determine mount point from hdiutil attach output")
	}

	// Parse device node for detach.
	deviceNode := parseDarwinDeviceNode(string(attachOut))

	fmt.Printf("Mounted image at %s\n", mountPoint)

	// Copy boot files.
	fmt.Printf("Copying Minos VII boot files from %s to image...\n", cfg.source)
	if err := copyTree(cfg.source, mountPoint); err != nil {
		detachDarwin(deviceNode, mountPoint)
		return fmt.Errorf("copy boot files: %w", err)
	}

	// Sync and detach.
	runQuiet("sync")
	if err := detachDarwin(deviceNode, mountPoint); err != nil {
		return fmt.Errorf("hdiutil detach: %w", err)
	}

	// Convert DMG to raw disk image.
	fmt.Println("Converting DMG to raw disk image...")
	cmd = exec.Command("hdiutil", "convert", dmgPath,
		"-format", "UDTO",
		"-o", cfg.imagePath+".cdr")
	cmd.Stdout = os.Stdout
	cmd.Stderr = os.Stderr
	if err := cmd.Run(); err != nil {
		// Fall back to direct rename if UDTO conversion fails.
		// Try UDRW conversion instead.
		cmd = exec.Command("hdiutil", "convert", dmgPath,
			"-format", "UDRW",
			"-o", cfg.imagePath+".raw")
		cmd.Stdout = os.Stdout
		cmd.Stderr = os.Stderr
		if err2 := cmd.Run(); err2 != nil {
			return fmt.Errorf("hdiutil convert: %w", err)
		}
		rawDmg := cfg.imagePath + ".raw.dmg"
		if _, err := os.Stat(rawDmg); err == nil {
			return os.Rename(rawDmg, cfg.imagePath)
		}
		rawImg := cfg.imagePath + ".raw"
		if _, err := os.Stat(rawImg); err == nil {
			return os.Rename(rawImg, cfg.imagePath)
		}
		return fmt.Errorf("hdiutil convert: could not find output file")
	}

	// The UDTO format creates a .cdr file which is a raw image.
	cdrPath := cfg.imagePath + ".cdr"
	if _, err := os.Stat(cdrPath); err == nil {
		return os.Rename(cdrPath, cfg.imagePath)
	}
	// Sometimes hdiutil appends .cdr to the full path.
	cdrPath2 := cfg.imagePath + ".cdr.cdr"
	if _, err := os.Stat(cdrPath2); err == nil {
		return os.Rename(cdrPath2, cfg.imagePath)
	}

	return nil
}

func parseDarwinMountPoint(output string) string {
	for _, line := range strings.Split(output, "\n") {
		fields := strings.Fields(line)
		if len(fields) >= 3 {
			// The mount point is the last field (may contain spaces).
			candidate := strings.TrimSpace(line)
			parts := strings.SplitN(candidate, "\t", 3)
			if len(parts) >= 3 {
				return strings.TrimSpace(parts[2])
			}
			// Fallback: look for /Volumes/ path.
			for i, f := range fields {
				if strings.HasPrefix(f, "/Volumes/") {
					return strings.Join(fields[i:], " ")
				}
			}
		}
	}
	return ""
}

func parseDarwinDeviceNode(output string) string {
	for _, line := range strings.Split(output, "\n") {
		fields := strings.Fields(line)
		if len(fields) >= 1 && strings.HasPrefix(fields[0], "/dev/disk") {
			return fields[0]
		}
	}
	return ""
}

func detachDarwin(deviceNode, mountPoint string) error {
	target := deviceNode
	if target == "" {
		target = mountPoint
	}
	cmd := exec.Command("hdiutil", "detach", target, "-force")
	cmd.Stdout = os.Stdout
	cmd.Stderr = os.Stderr
	return cmd.Run()
}

func createImageLinux(cfg config) error {
	// Create sparse file.
	file, err := os.Create(cfg.imagePath)
	if err != nil {
		return fmt.Errorf("create image: %w", err)
	}
	if err := file.Truncate(cfg.imageSize); err != nil {
		_ = file.Close()
		_ = os.Remove(cfg.imagePath)
		return fmt.Errorf("truncate image: %w", err)
	}
	_ = file.Close()

	// Format as FAT32.
	cmd := exec.Command("mkfs.fat", "-F", "32", "-n", "MINOSVII", cfg.imagePath)
	cmd.Stdout = os.Stdout
	cmd.Stderr = os.Stderr
	if err := cmd.Run(); err != nil {
		_ = os.Remove(cfg.imagePath)
		return fmt.Errorf("mkfs.fat: %w", err)
	}

	// Create a temporary mount point.
	mountDir, err := os.MkdirTemp("", "mvii-usb-mount-")
	if err != nil {
		return err
	}
	defer os.RemoveAll(mountDir)

	// Mount the image.
	cmd = exec.Command("mount", "-o", "loop", cfg.imagePath, mountDir)
	cmd.Stdout = os.Stdout
	cmd.Stderr = os.Stderr
	if err := cmd.Run(); err != nil {
		return fmt.Errorf("mount image: %w (try running as root)", err)
	}
	defer func() {
		runQuiet("umount", mountDir)
	}()

	// Copy boot files.
	fmt.Printf("Copying Minos VII boot files from %s to image...\n", cfg.source)
	if err := copyTree(cfg.source, mountDir); err != nil {
		return fmt.Errorf("copy boot files: %w", err)
	}

	runQuiet("sync")

	// Unmount.
	cmd = exec.Command("umount", mountDir)
	cmd.Stdout = os.Stdout
	cmd.Stderr = os.Stderr
	if err := cmd.Run(); err != nil {
		return fmt.Errorf("umount: %w", err)
	}

	fmt.Println("Disk image created successfully.")
	return nil
}

// ---------------------------------------------------------------------------
// UDC enumeration
// ---------------------------------------------------------------------------

type udcInfo struct {
	Name  string
	State string
}

func listUDCs() ([]udcInfo, error) {
	if runtime.GOOS != "linux" {
		fmt.Println("USB Device Controllers are only available on Linux.")
		fmt.Println("On macOS, use -image-only to create a disk image, then transfer it to a Linux device.")
		return nil, nil
	}

	entries, err := os.ReadDir("/sys/class/udc")
	if err != nil {
		if errors.Is(err, os.ErrNotExist) {
			return nil, errors.New("ConfigFS USB gadget support is not available; ensure CONFIG_USB_CONFIGFS is enabled in your kernel")
		}
		return nil, fmt.Errorf("read /sys/class/udc: %w", err)
	}

	var udcs []udcInfo
	for _, entry := range entries {
		state := strings.TrimSpace(readSmallFile(filepath.Join("/sys/class/udc", entry.Name(), "state")))
		udcs = append(udcs, udcInfo{
			Name:  entry.Name(),
			State: state,
		})
	}
	return udcs, nil
}

func printUDCs(udcs []udcInfo) {
	if len(udcs) == 0 {
		fmt.Println("No USB Device Controllers found.")
		fmt.Println()
		fmt.Println("USB gadget mode requires hardware with a USB Device Controller (UDC).")
		fmt.Println("Common devices with UDC support:")
		fmt.Println("  - Raspberry Pi (via dwc2 overlay)")
		fmt.Println("  - BeagleBone")
		fmt.Println("  - Many ARM SBCs with OTG ports")
		return
	}
	fmt.Printf("Available USB Device Controllers:\n")
	for i, udc := range udcs {
		state := udc.State
		if state == "" {
			state = "unknown"
		}
		fmt.Printf("  %d. %s  [%s]\n", i+1, udc.Name, state)
	}
}

func autoDetectUDC() (string, error) {
	udcs, err := listUDCs()
	if err != nil {
		return "", err
	}
	if len(udcs) == 0 {
		return "", errors.New("no USB Device Controllers found; USB gadget mode requires UDC hardware")
	}

	// Prefer an unconfigured UDC.
	for _, udc := range udcs {
		if udc.State == "not attached" || udc.State == "" {
			fmt.Printf("Auto-detected UDC: %s\n", udc.Name)
			return udc.Name, nil
		}
	}

	// Fall back to the first one.
	fmt.Printf("Auto-detected UDC: %s (state: %s)\n", udcs[0].Name, udcs[0].State)
	return udcs[0].Name, nil
}

// ---------------------------------------------------------------------------
// ConfigFS gadget setup
// ---------------------------------------------------------------------------

const configfsRoot = "/sys/kernel/config/usb_gadget"

func setupGadget(cfg config) error {
	gadgetDir := filepath.Join(configfsRoot, cfg.gadgetName)

	// Ensure configfs is mounted.
	if _, err := os.Stat(configfsRoot); errors.Is(err, os.ErrNotExist) {
		// Try to load the module and mount configfs.
		runQuiet("modprobe", "libcomposite")
		if _, err := os.Stat("/sys/kernel/config"); errors.Is(err, os.ErrNotExist) {
			if err := os.MkdirAll("/sys/kernel/config", 0755); err != nil {
				return fmt.Errorf("create configfs mount point: %w", err)
			}
			cmd := exec.Command("mount", "-t", "configfs", "none", "/sys/kernel/config")
			if err := cmd.Run(); err != nil {
				return fmt.Errorf("mount configfs: %w", err)
			}
		}
	}

	// Clean up any existing gadget with the same name.
	if _, err := os.Stat(gadgetDir); err == nil {
		fmt.Printf("Cleaning up existing gadget %s...\n", cfg.gadgetName)
		if err := teardownGadget(cfg.gadgetName); err != nil {
			return fmt.Errorf("cleanup existing gadget: %w", err)
		}
	}

	// Create gadget directory.
	if err := os.MkdirAll(gadgetDir, 0755); err != nil {
		return fmt.Errorf("create gadget dir: %w", err)
	}

	// Set VID/PID.
	if err := writeConfigFS(gadgetDir, "idVendor", cfg.vid); err != nil {
		return err
	}
	if err := writeConfigFS(gadgetDir, "idProduct", cfg.pid); err != nil {
		return err
	}
	if err := writeConfigFS(gadgetDir, "bcdUSB", "0x0200"); err != nil {
		return err
	}
	if err := writeConfigFS(gadgetDir, "bcdDevice", "0x0100"); err != nil {
		return err
	}

	// Create strings directory.
	stringsDir := filepath.Join(gadgetDir, "strings", "0x409")
	if err := os.MkdirAll(stringsDir, 0755); err != nil {
		return fmt.Errorf("create strings dir: %w", err)
	}
	if err := writeConfigFS(stringsDir, "manufacturer", cfg.manufacturer); err != nil {
		return err
	}
	if err := writeConfigFS(stringsDir, "product", cfg.product); err != nil {
		return err
	}
	if err := writeConfigFS(stringsDir, "serialnumber", cfg.serial); err != nil {
		return err
	}

	// Create configuration.
	configDir := filepath.Join(gadgetDir, "configs", "c.1")
	if err := os.MkdirAll(configDir, 0755); err != nil {
		return fmt.Errorf("create config dir: %w", err)
	}
	if err := writeConfigFS(configDir, "MaxPower", "250"); err != nil {
		return err
	}

	configStringsDir := filepath.Join(configDir, "strings", "0x409")
	if err := os.MkdirAll(configStringsDir, 0755); err != nil {
		return fmt.Errorf("create config strings dir: %w", err)
	}
	if err := writeConfigFS(configStringsDir, "configuration", "Mass Storage"); err != nil {
		return err
	}

	// Create mass_storage function.
	funcDir := filepath.Join(gadgetDir, "functions", "mass_storage.usb0")
	if err := os.MkdirAll(funcDir, 0755); err != nil {
		return fmt.Errorf("create function dir: %w", err)
	}

	lunDir := filepath.Join(funcDir, "lun.0")
	// lun.0 is usually auto-created when the function directory is made.
	if _, err := os.Stat(lunDir); errors.Is(err, os.ErrNotExist) {
		if err := os.MkdirAll(lunDir, 0755); err != nil {
			return fmt.Errorf("create lun dir: %w", err)
		}
	}

	// Set the backing file.
	absImage, err := filepath.Abs(cfg.imagePath)
	if err != nil {
		return err
	}
	if err := writeConfigFS(lunDir, "file", absImage); err != nil {
		return fmt.Errorf("set LUN file: %w", err)
	}
	if err := writeConfigFS(lunDir, "removable", "1"); err != nil {
		return err
	}
	if cfg.readOnly {
		if err := writeConfigFS(lunDir, "ro", "1"); err != nil {
			return err
		}
	} else {
		if err := writeConfigFS(lunDir, "ro", "0"); err != nil {
			return err
		}
	}

	// Symlink function into config.
	symlink := filepath.Join(configDir, "mass_storage.usb0")
	if err := os.Symlink(funcDir, symlink); err != nil {
		return fmt.Errorf("symlink function to config: %w", err)
	}

	// Enable the gadget by writing UDC name.
	if err := writeConfigFS(gadgetDir, "UDC", cfg.udcName); err != nil {
		return fmt.Errorf("bind to UDC %s: %w", cfg.udcName, err)
	}

	return nil
}

func teardownGadget(gadgetName string) error {
	gadgetDir := filepath.Join(configfsRoot, gadgetName)
	if _, err := os.Stat(gadgetDir); errors.Is(err, os.ErrNotExist) {
		return nil
	}

	// Disable the gadget.
	_ = writeConfigFS(gadgetDir, "UDC", "")

	// Remove symlinks from configs.
	configDir := filepath.Join(gadgetDir, "configs", "c.1")
	if entries, err := os.ReadDir(configDir); err == nil {
		for _, entry := range entries {
			path := filepath.Join(configDir, entry.Name())
			if info, err := os.Lstat(path); err == nil && info.Mode()&os.ModeSymlink != 0 {
				_ = os.Remove(path)
			}
		}
	}

	// Remove config strings.
	_ = os.Remove(filepath.Join(configDir, "strings", "0x409"))

	// Remove configs directory.
	_ = os.Remove(configDir)

	// Remove functions.
	funcDir := filepath.Join(gadgetDir, "functions")
	if entries, err := os.ReadDir(funcDir); err == nil {
		for _, entry := range entries {
			fpath := filepath.Join(funcDir, entry.Name())
			// Remove LUN subdirectories first.
			if lunEntries, err := os.ReadDir(fpath); err == nil {
				for _, lunEntry := range lunEntries {
					if lunEntry.IsDir() {
						_ = os.Remove(filepath.Join(fpath, lunEntry.Name()))
					}
				}
			}
			_ = os.Remove(fpath)
		}
	}

	// Remove gadget strings.
	_ = os.Remove(filepath.Join(gadgetDir, "strings", "0x409"))

	// Remove gadget directory.
	return os.Remove(gadgetDir)
}

func writeConfigFS(dir, name, value string) error {
	path := filepath.Join(dir, name)
	if err := os.WriteFile(path, []byte(value), 0644); err != nil {
		return fmt.Errorf("write %s: %w", path, err)
	}
	return nil
}

// ---------------------------------------------------------------------------
// Sudo re-execution
// ---------------------------------------------------------------------------

func rerunWithSudo() error {
	sudo, err := exec.LookPath("sudo")
	if err != nil {
		return errors.New("root privileges are required for USB gadget mode; rerun with sudo")
	}
	exe, err := os.Executable()
	if err != nil {
		return err
	}

	fmt.Println("Root privileges are required for ConfigFS gadget setup.")
	fmt.Println("Re-running with sudo...")

	cmd := exec.Command(sudo, append([]string{exe}, os.Args[1:]...)...)
	cmd.Stdin = os.Stdin
	cmd.Stdout = os.Stdout
	cmd.Stderr = os.Stderr
	return cmd.Run()
}

// ---------------------------------------------------------------------------
// File tree copy (shared with mvii-prepare pattern)
// ---------------------------------------------------------------------------

func copyTree(src, dst string) error {
	return filepath.WalkDir(src, func(path string, entry fs.DirEntry, walkErr error) error {
		if walkErr != nil {
			return walkErr
		}
		rel, err := filepath.Rel(src, path)
		if err != nil {
			return err
		}
		if rel == "." {
			return nil
		}
		if filepath.ToSlash(rel) == "boot/data.bin" {
			return nil
		}
		if shouldSkipCopyEntry(entry.Name()) {
			if entry.IsDir() {
				return filepath.SkipDir
			}
			return nil
		}
		target := filepath.Join(dst, rel)
		info, err := entry.Info()
		if err != nil {
			return err
		}
		if entry.IsDir() {
			if err := os.MkdirAll(target, info.Mode().Perm()); err != nil {
				return fmt.Errorf("mkdir %s: %w", target, err)
			}
			return nil
		}
		if err := copyFile(path, target, info.Mode().Perm()); err != nil {
			return fmt.Errorf("copy %s -> %s: %w", path, target, err)
		}
		return nil
	})
}

func shouldSkipCopyEntry(name string) bool {
	switch name {
	case ".DS_Store", ".Trashes", ".Spotlight-V100", ".fseventsd":
		return true
	}
	return strings.HasPrefix(name, "._")
}

func copyFile(src, dst string, mode fs.FileMode) error {
	if err := os.MkdirAll(filepath.Dir(dst), 0755); err != nil {
		return err
	}
	in, err := os.Open(src)
	if err != nil {
		return err
	}
	defer in.Close()

	out, err := os.OpenFile(dst, os.O_CREATE|os.O_TRUNC|os.O_WRONLY, portableCopyMode(mode))
	if err != nil {
		return err
	}

	buf := make([]byte, 1024*1024)
	if _, err := io.CopyBuffer(out, in, buf); err != nil {
		_ = out.Close()
		return err
	}
	if err := out.Sync(); err != nil {
		_ = out.Close()
		return err
	}
	return out.Close()
}

func portableCopyMode(mode fs.FileMode) fs.FileMode {
	if runtime.GOOS == "darwin" {
		return 0666
	}
	return mode
}

// ---------------------------------------------------------------------------
// Utilities
// ---------------------------------------------------------------------------

func readSmallFile(path string) string {
	data, err := os.ReadFile(path)
	if err != nil {
		return ""
	}
	return string(data)
}

func humanBytes(n uint64) string {
	const unit = 1000
	if n < unit {
		return fmt.Sprintf("%d B", n)
	}
	div, exp := uint64(unit), 0
	for n/div >= unit && exp < 4 {
		div *= unit
		exp++
	}
	return fmt.Sprintf("%.1f %cB", float64(n)/float64(div), "kMGTPE"[exp])
}

func runQuiet(name string, args ...string) {
	_ = exec.Command(name, args...).Run()
}

// fileExists is unused on purpose; keeping the helper for parity with other deployment tools.
func fileExists(path string) bool {
	st, err := os.Stat(path)
	return err == nil && !st.IsDir()
}

// humanBytesIEC formats bytes using binary units (unused, for reference).
func humanBytesIEC(n uint64) string {
	const unit = 1024
	if n < unit {
		return strconv.FormatUint(n, 10) + " B"
	}
	div, exp := uint64(unit), 0
	for n/div >= unit && exp < 4 {
		div *= unit
		exp++
	}
	return fmt.Sprintf("%.1f %ciB", float64(n)/float64(div), "KMGTPE"[exp])
}
