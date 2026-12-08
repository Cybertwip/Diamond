// SPDX-License-Identifier: BSD-3-Clause
// Copyright (c) 2026 the Diamond contributors.

// Package qdlcli is the shared command line for qdl and mvii-flash's Qualcomm
// backend. It validates all inputs before opening a device or uploading code.
package qdlcli

import (
	"bufio"
	"context"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"flag"
	"fmt"
	"io"
	"os"
	"path/filepath"
	"strconv"
	"strings"
	"time"

	"powerengine/deployment/internal/qdl"
)

type stringsFlag []string

func (s *stringsFlag) String() string { return strings.Join(*s, ", ") }
func (s *stringsFlag) Set(value string) error {
	if strings.TrimSpace(value) == "" {
		return errors.New("path must not be empty")
	}
	*s = append(*s, value)
	return nil
}

type options struct {
	command, programmer, device, serial, storage, backend, target, output, readMode string
	xmls, includes                                                                  stringsFlag
	maxPayload                                                                      int
	timeout, wait                                                                   time.Duration
	yes, dryRun, skipReset, debug, list, json, firehose                             bool
	startSector, numSectors, sectorSize                                             uint64
	physicalPartition                                                               uint
}

func newFlags(stderr io.Writer) (*flag.FlagSet, *options) {
	o := &options{command: "flash"}
	fs := flag.NewFlagSet("qdl", flag.ContinueOnError)
	fs.SetOutput(stderr)
	fs.StringVar(&o.programmer, "programmer", "", "matching OEM Sahara programmer (.mbn/.elf); never MVIIFlash.bin")
	fs.Var(&o.xmls, "rawprogram", "rawprogram XML path; repeat for multiple files")
	fs.Var(&o.xmls, "patch", "patch XML path; repeat for multiple files")
	fs.Var(&o.includes, "include", "additional image search directory; repeat as needed")
	fs.StringVar(&o.device, "device", "auto", "EDL USB ID printed by list, serial, or auto (one device only)")
	fs.StringVar(&o.serial, "serial", "", "select the EDL device by USB serial")
	fs.StringVar(&o.storage, "storage", "emmc", "target storage: emmc or ufs")
	fs.StringVar(&o.backend, "backend", "qdl", "qdl, qualcomm, qualcomm-edl, edl, usb, or auto")
	fs.StringVar(&o.target, "target", "qualcomm", "qualcomm, alcatel-9006w, 9006w, arm, or arm64")
	fs.IntVar(&o.maxPayload, "max-payload", 1024*1024, "requested Firehose maximum payload in bytes")
	fs.DurationVar(&o.timeout, "timeout", 30*time.Second, "timeout for each protocol exchange")
	fs.DurationVar(&o.wait, "wait", 30*time.Second, "maximum wait for an EDL device; 0 scans once")
	fs.BoolVar(&o.yes, "yes", false, "accept the displayed flash plan without an interactive prompt")
	fs.BoolVar(&o.dryRun, "dry-run", false, "validate programmer, XML and every image; never open USB")
	fs.BoolVar(&o.skipReset, "skip-reset", false, "leave Firehose running after a successful flash")
	fs.BoolVar(&o.debug, "debug", false, "print Sahara and Firehose protocol messages")
	fs.BoolVar(&o.list, "list", false, "list matching EDL interfaces without claiming or flashing them")
	fs.BoolVar(&o.json, "json", false, "JSON output for list or dry-run")
	fs.BoolVar(&o.firehose, "firehose", false, "connect to an already running Firehose; skip Sahara upload")
	fs.StringVar(&o.readMode, "read-mode", "standard", "read response: standard (initial ACK) or direct (raw bytes first; final ACK still required)")
	fs.StringVar(&o.output, "output", "", "read: destination for the backup (must not already exist)")
	fs.Uint64Var(&o.startSector, "start-sector", 0, "read: starting sector (hex or decimal)")
	fs.Uint64Var(&o.numSectors, "num-sectors", 0, "read: number of sectors")
	fs.Uint64Var(&o.sectorSize, "sector-size", 512, "read: sector size, 512 or 4096")
	fs.UintVar(&o.physicalPartition, "physical-partition", 0, "read: physical storage partition/LUN")
	fs.Usage = func() {
		fmt.Fprintln(stderr, "Native Go Qualcomm Sahara / Firehose flasher")
		fmt.Fprintln(stderr, "Usage: qdl [options] programmer.mbn rawprogram.xml [patch.xml ...]")
		fmt.Fprintln(stderr, "       qdl list [-json]")
		fmt.Fprintln(stderr, "       qdl read -programmer loader.mbn -start-sector N -num-sectors N -output backup.bin")
		fmt.Fprintln(stderr, "       mvii-flash -backend qdl [the same options]")
		fmt.Fprintln(stderr, "USB access requires a build with -tags libusb and libusb-1.0.")
		fmt.Fprintln(stderr, "")
		fs.PrintDefaults()
	}
	return fs, o
}

// interspersedFlags supports qdl's natural 'programmer XML --option value'
// syntax while preserving boolean options and the explicit -- terminator.
func interspersedFlags(fs *flag.FlagSet, args []string) ([]string, error) {
	var flags, positional []string
	for i := 0; i < len(args); i++ {
		a := args[i]
		if a == "--" {
			positional = append(positional, args[i+1:]...)
			break
		}
		if a == "-" || !strings.HasPrefix(a, "-") {
			positional = append(positional, a)
			continue
		}
		name, _, hasValue := strings.Cut(strings.TrimLeft(a, "-"), "=")
		f := fs.Lookup(name)
		if f == nil && name != "h" && name != "help" {
			return nil, fmt.Errorf("unknown Qualcomm option %q (use -backend qdl -h)", a)
		}
		flags = append(flags, a)
		isBool := name == "h" || name == "help"
		if f != nil {
			if b, ok := f.Value.(interface{ IsBoolFlag() bool }); ok {
				isBool = b.IsBoolFlag()
			}
		}
		if !hasValue && !isBool {
			if i+1 == len(args) {
				return nil, fmt.Errorf("option %s requires a value", a)
			}
			i++
			flags = append(flags, args[i])
		}
	}
	return append(append(flags, "--"), positional...), nil
}

func parse(args []string, stderr io.Writer) (*options, error) {
	fs, o := newFlags(stderr)
	ordered, err := interspersedFlags(fs, args)
	if err != nil {
		return nil, err
	}
	if err := fs.Parse(ordered); err != nil {
		return nil, err
	}
	positionals := fs.Args()
	skipPositionals := 0
	if len(positionals) > 0 {
		switch positionals[0] {
		case "list", "flash", "read":
			o.command = positionals[0]
			positionals = positionals[1:]
			skipPositionals++
		}
	}
	if o.list {
		o.command = "list"
	}
	if o.command != "list" && !o.firehose && o.programmer == "" && len(positionals) > 0 {
		o.programmer = positionals[0]
		positionals = positionals[1:]
		skipPositionals++
	}
	for _, value := range positionals {
		if !strings.EqualFold(filepath.Ext(value), ".xml") {
			return nil, fmt.Errorf("unexpected argument %q; images must be referenced by rawprogram XML", value)
		}
	}
	// Preserve operation order even when positional XML files and repeatable
	// -rawprogram/-patch flags are mixed. Running a GPT patch before the image
	// it describes would silently undo that patch on the next program command.
	o.xmls = descriptorOrder(fs, args, skipPositionals)
	if !oneOf(strings.ToLower(o.backend), "qdl", "qualcomm", "qualcomm-edl", "edl", "usb", "auto") {
		return nil, fmt.Errorf("Qualcomm options cannot be used with -backend %s", o.backend)
	}
	if !oneOf(strings.ToLower(o.target), "qualcomm", "alcatel-9006w", "9006w", "arm", "arm64") {
		return nil, fmt.Errorf("Qualcomm backend cannot flash target %q", o.target)
	}
	o.storage = strings.ToLower(o.storage)
	if !oneOf(o.storage, "emmc", "ufs") {
		return nil, fmt.Errorf("unsupported storage %q; expected emmc or ufs", o.storage)
	}
	if !oneOf(o.readMode, "standard", "direct") {
		return nil, errors.New("read-mode must be standard or direct")
	}
	var explicitReadMode bool
	fs.Visit(func(f *flag.Flag) {
		if f.Name == "read-mode" {
			explicitReadMode = true
		}
	})
	if explicitReadMode && o.command != "read" {
		return nil, errors.New("-read-mode requires the read subcommand")
	}
	if o.timeout <= 0 || o.wait < 0 {
		return nil, errors.New("timeout must be positive and wait must be non-negative")
	}
	if o.maxPayload < 4096 || o.maxPayload > 16*1024*1024 || o.maxPayload%512 != 0 {
		return nil, errors.New("max-payload must be a multiple of 512 between 4096 and 16777216")
	}
	if o.serial != "" {
		if o.device != "auto" && o.device != "" && o.device != o.serial {
			return nil, errors.New("choose either -device or -serial, not conflicting selectors")
		}
		o.device = o.serial
	}
	if o.command == "list" {
		if o.programmer != "" || len(o.xmls) != 0 || o.output != "" {
			return nil, errors.New("list does not accept a programmer, XML, or read output")
		}
		return o, nil
	}
	if o.programmer == "" && !o.firehose {
		return nil, errors.New("a matching OEM programmer is required: -programmer /path/to/prog_firehose.mbn")
	}
	if o.firehose && o.programmer != "" {
		return nil, errors.New("-firehose skips Sahara; omit -programmer or remove -firehose")
	}
	if o.json && !o.dryRun {
		return nil, errors.New("-json is supported with list or -dry-run")
	}
	if o.command == "read" {
		if len(o.xmls) != 0 || o.numSectors == 0 || o.output == "" {
			return nil, errors.New("read requires -num-sectors and -output, and does not accept XML files")
		}
		if o.sectorSize != 512 && o.sectorSize != 4096 {
			return nil, errors.New("read sector-size must be 512 or 4096")
		}
		if o.physicalPartition > 255 || o.numSectors > uint64(1<<63-1)/o.sectorSize || o.startSector > ^uint64(0)-o.numSectors {
			return nil, errors.New("read range or physical partition is out of bounds")
		}
	} else if len(o.xmls) == 0 {
		return nil, errors.New("flash needs at least one rawprogram XML; no partition offsets are inferred from a board profile")
	} else if o.output != "" || o.numSectors != 0 {
		return nil, errors.New("read options require the read subcommand")
	}
	return o, nil
}

func descriptorOrder(fs *flag.FlagSet, args []string, skipPositionals int) stringsFlag {
	var paths stringsFlag
	positionalOnly := false
	for i := 0; i < len(args); i++ {
		a := args[i]
		if a == "--" && !positionalOnly {
			positionalOnly = true
			continue
		}
		if positionalOnly || !strings.HasPrefix(a, "-") || a == "-" {
			if skipPositionals > 0 {
				skipPositionals--
			} else {
				paths = append(paths, a)
			}
			continue
		}
		name, value, hasValue := strings.Cut(strings.TrimLeft(a, "-"), "=")
		f := fs.Lookup(name)
		if f == nil {
			continue // help/invalid options were handled by Parse
		}
		isBool := false
		if b, ok := f.Value.(interface{ IsBoolFlag() bool }); ok {
			isBool = b.IsBoolFlag()
		}
		if !hasValue && !isBool && i+1 < len(args) {
			i++
			value = args[i]
		}
		if name == "rawprogram" || name == "patch" {
			paths = append(paths, value)
		}
	}
	return paths
}

func oneOf(value string, choices ...string) bool {
	for _, choice := range choices {
		if value == choice {
			return true
		}
	}
	return false
}

// Run is used by both public commands. Every image is validated before USB
// discovery, and the selected serial/USB identity is shown before confirmation.
func Run(ctx context.Context, args []string, stdin io.Reader, stdout, stderr io.Writer) error {
	return run(ctx, args, stdin, stdout, stderr, nil)
}

// RunSelected preserves a device identity selected by a GUI before its
// confirmation dialog. It cannot silently replace that identity by a device
// that later reuses the same USB bus/address.
func RunSelected(ctx context.Context, args []string, stdin io.Reader, stdout, stderr io.Writer, expected qdl.DeviceInfo) error {
	if expected.ID == "" {
		return errors.New("an observed Qualcomm USB identity is required")
	}
	return run(ctx, args, stdin, stdout, stderr, &expected)
}

func run(ctx context.Context, args []string, stdin io.Reader, stdout, stderr io.Writer, expected *qdl.DeviceInfo) error {
	o, err := parse(args, stderr)
	if errors.Is(err, flag.ErrHelp) {
		return nil
	}
	if err != nil {
		return err
	}
	if expected != nil {
		if o.device != "" && o.device != "auto" && !strings.EqualFold(o.device, expected.ID) && !strings.EqualFold(o.device, expected.Serial) {
			return errors.New("command selector conflicts with the confirmed Qualcomm device")
		}
		o.device = expected.ID
	}
	if o.command == "list" {
		return List(ctx, stdout, o.json)
	}
	var programmerHash string
	if !o.firehose {
		if err := qdl.ValidateProgrammer(o.programmer); err != nil {
			return err
		}
		programmerHash, err = fileHash(o.programmer)
		if err != nil {
			return err
		}
	}
	var plan *qdl.Plan
	if o.command == "flash" {
		plan, err = qdl.LoadPlan(o.xmls, o.includes)
		if err != nil {
			return fmt.Errorf("flash preflight: %w", err)
		}
		if len(plan.Operations) == 0 {
			return errors.New("flash preflight: no operations; the device was not opened")
		}
	} else {
		for _, path := range []string{o.output, o.output + ".partial"} {
			if _, err := os.Lstat(path); err == nil {
				return fmt.Errorf("backup destination already exists: %s", path)
			} else if !errors.Is(err, os.ErrNotExist) {
				return err
			}
		}
	}
	if o.json {
		readMode := ""
		if o.command == "read" {
			readMode = o.readMode
		}
		return json.NewEncoder(stdout).Encode(struct {
			Mode             string    `json:"mode"`
			Storage          string    `json:"storage"`
			Programmer       string    `json:"programmer,omitempty"`
			ProgrammerSHA256 string    `json:"programmer_sha256,omitempty"`
			Plan             *qdl.Plan `json:"plan,omitempty"`
			ReadStart        uint64    `json:"read_start_sector,omitempty"`
			ReadCount        uint64    `json:"read_num_sectors,omitempty"`
			SectorSize       uint64    `json:"sector_size"`
			Physical         uint      `json:"physical_partition"`
			ReadMode         string    `json:"read_mode,omitempty"`
		}{"dry-run", o.storage, o.programmer, programmerHash, plan, o.startSector, o.numSectors, o.sectorSize, o.physicalPartition, readMode})
	}
	if programmerHash != "" {
		fmt.Fprintf(stdout, "Programmer: %s\nSHA256: %s\n", o.programmer, programmerHash)
	}
	if plan != nil {
		printPlan(stdout, plan)
	} else {
		fmt.Fprintf(stdout, "Read LUN %d, sector %d, %d sectors x %d bytes -> %s\n", o.physicalPartition, o.startSector, o.numSectors, o.sectorSize, o.output)
	}
	if o.dryRun {
		fmt.Fprintln(stdout, "Dry run passed. No USB device was opened and no storage was modified.")
		return nil
	}
	info, err := waitForDevice(ctx, o.device, o.wait, stderr)
	if err != nil {
		return err
	}
	if expected != nil {
		info = *expected // checked against a fresh enumeration before claiming USB
	}
	fmt.Fprintf(stdout, "Selected Qualcomm EDL: %s USB %04x:%04x serial=%q\n", info.ID, info.VendorID, info.ProductID, info.Serial)
	if o.command == "flash" && !o.yes {
		fmt.Fprint(stdout, "Type FLASH QUALCOMM to execute this plan: ")
		line, readErr := bufio.NewReader(stdin).ReadString('\n')
		if readErr != nil && !errors.Is(readErr, io.EOF) {
			return readErr
		}
		if strings.TrimSpace(line) != "FLASH QUALCOMM" {
			return errors.New("confirmation did not match; no device was opened")
		}
	}
	// Recheck files after any wait/confirmation, before uploading code or
	// claiming the selected device. Execution checks the source files again.
	if plan != nil {
		if err := plan.Validate(); err != nil {
			return fmt.Errorf("flash inputs changed before device access: %w", err)
		}
	}
	if !o.firehose {
		current, err := fileHash(o.programmer)
		if err != nil {
			return err
		}
		if current != programmerHash {
			return errors.New("programmer changed after preflight; no device was opened")
		}
	}
	// Revalidate the descriptor identity observed before confirmation before
	// claiming an interface, never a new 'first device' search.
	transport, err := qdl.OpenSelectedDevice(ctx, info)
	if err != nil {
		return err
	}
	defer transport.Close()
	var logf func(string, ...any)
	if o.debug {
		logf = func(format string, args ...any) { fmt.Fprintf(stderr, format+"\n", args...) }
	}
	if !o.firehose {
		fmt.Fprintln(stdout, "Uploading programmer with Sahara...")
		if err := qdl.UploadProgrammer(ctx, transport, o.programmer, qdl.SaharaOptions{Timeout: o.timeout, AllowDonePending: true, Logf: logf}); err != nil {
			return fmt.Errorf("Sahara: %w", err)
		}
	}
	firehose := qdl.NewFirehose(transport, qdl.FirehoseOptions{
		MemoryName: o.storage, MaxPayloadSize: o.maxPayload, ReadMode: o.readMode, Timeout: o.timeout, Logf: logf,
		Progress: func(label string, done, total uint64) {
			if done == total {
				fmt.Fprintf(stdout, "Completed %s: %d bytes\n", label, total)
			}
		},
	})
	if err := firehose.Configure(ctx); err != nil {
		return fmt.Errorf("Firehose configure: %w", err)
	}
	if o.command == "read" {
		return backup(ctx, firehose, o, stdout)
	}
	if err := firehose.Execute(ctx, plan); err != nil {
		return fmt.Errorf("Firehose flash stopped: %w; device was not reset", err)
	}
	if !o.skipReset {
		if err := firehose.Reset(ctx); err != nil {
			return fmt.Errorf("flash completed but reset failed: %w", err)
		}
	}
	fmt.Fprintf(stdout, "Flash completed: %d operations, %d bytes streamed.\n", len(plan.Operations), plan.TotalBytes)
	return nil
}

func fileHash(path string) (string, error) {
	f, err := os.Open(path)
	if err != nil {
		return "", err
	}
	defer f.Close()
	h := sha256.New()
	if _, err := io.Copy(h, f); err != nil {
		return "", err
	}
	return hex.EncodeToString(h.Sum(nil)), nil
}

func printPlan(out io.Writer, p *qdl.Plan) {
	fmt.Fprintf(out, "Validated flash plan: %d operations; %d bytes streamed\n", len(p.Operations), p.TotalBytes)
	for _, op := range p.Operations {
		fmt.Fprintf(out, "  %-7s LUN=%d sector=%s count=%d sector-size=%d label=%q file=%q\n", op.Kind, op.PhysicalPartition, op.StartSector, op.NumSectors, op.SectorSize, op.Label, op.Filename)
	}
	for _, skip := range p.Skipped {
		fmt.Fprintf(out, "  skipped: %s\n", skip)
	}
}

// List reads USB descriptors only. It never uploads a programmer or claims an
// interface, and reports access failures instead of calling them 'no devices'.
func List(ctx context.Context, out io.Writer, asJSON bool) error {
	devices, err := qdl.ListDevices(ctx)
	if err != nil {
		return err
	}
	if asJSON {
		if devices == nil {
			devices = []qdl.DeviceInfo{}
		}
		return json.NewEncoder(out).Encode(devices)
	}
	if len(devices) == 0 {
		fmt.Fprintln(out, "Qualcomm EDL: no matching interfaces detected")
	}
	for _, d := range devices {
		fmt.Fprintf(out, "%s USB %04x:%04x serial=%q interface=%d bulk-in=0x%02x bulk-out=0x%02x\n", d.ID, d.VendorID, d.ProductID, d.Serial, d.Interface, d.InEndpoint, d.OutEndpoint)
		if d.AccessError != "" {
			fmt.Fprintf(out, "  access: %s\n", d.AccessError)
		}
	}
	return nil
}

func waitForDevice(ctx context.Context, selector string, wait time.Duration, out io.Writer) (qdl.DeviceInfo, error) {
	end := time.Now().Add(wait)
	printed := false
	for {
		devices, err := qdl.ListDevices(ctx)
		if err != nil {
			return qdl.DeviceInfo{}, err
		}
		selected, selectionErr := qdl.SelectDevice(devices, selector)
		if selectionErr == nil {
			return selected, nil
		}
		if !errors.Is(selectionErr, qdl.ErrDeviceNotFound) {
			return qdl.DeviceInfo{}, selectionErr
		}
		if time.Now().After(end) || wait == 0 {
			return qdl.DeviceInfo{}, fmt.Errorf("no Qualcomm EDL interface matches %q; enter EDL mode and use list to inspect USB devices", selector)
		}
		if !printed {
			fmt.Fprintf(out, "Waiting up to %s for Qualcomm EDL %q...\n", wait, selector)
			printed = true
		}
		delay := min(200*time.Millisecond, time.Until(end))
		timer := time.NewTimer(delay)
		select {
		case <-ctx.Done():
			timer.Stop()
			return qdl.DeviceInfo{}, ctx.Err()
		case <-timer.C:
		}
	}
}

func backup(ctx context.Context, f *qdl.Firehose, o *options, out io.Writer) error {
	// O_EXCL prevents replacing a previous backup, including a symlink. Failure
	// leaves an explicitly named .partial file for inspection, never a success.
	partial := o.output + ".partial"
	dst, err := os.OpenFile(partial, os.O_CREATE|os.O_EXCL|os.O_WRONLY, 0600)
	if err != nil {
		return err
	}
	h := sha256.New()
	err = f.Read(ctx, uint32(o.physicalPartition), o.startSector, o.numSectors, o.sectorSize, io.MultiWriter(dst, h))
	if err == nil {
		err = dst.Sync()
	}
	closeErr := dst.Close()
	if err == nil {
		err = closeErr
	}
	if err != nil {
		return fmt.Errorf("backup interrupted; partial data retained in %s: %w", partial, err)
	}
	// Linking rather than rename guarantees an existing destination is never
	// overwritten if another process creates it while the read is in progress.
	if err := os.Link(partial, o.output); err != nil {
		return fmt.Errorf("backup data complete in %s, but could not publish %s: %w", partial, o.output, err)
	}
	if err := os.Remove(partial); err != nil {
		fmt.Fprintf(out, "Backup complete; could not remove duplicate %s: %v\n", partial, err)
	}
	fmt.Fprintf(out, "Backup complete: %s (%s bytes)\nSHA256: %x\n", o.output, strconv.FormatUint(o.numSectors*o.sectorSize, 10), h.Sum(nil))
	return nil
}
