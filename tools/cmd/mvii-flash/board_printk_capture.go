// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package main

import (
	"context"
	"errors"
	"fmt"
	"io"
	"os"
	"path/filepath"
	"regexp"
	"strconv"
	"strings"
	"time"

	"powerengine/deployment/internal/qdl"
)

// Private adapter for the board evidence collector. The public flash command
// line has no memory address, size, profile, write, or reset option for this
// operation. Its only target is a pinned 05c6:9008 interface and the existing
// hash-checked Alcatel programmer.
type pixi7LogCaptureOptions struct {
	device string
	output string
}

type pixi7LogSession interface {
	ReadPixi7Printk(context.Context, func(string, []byte) error) error
}

type pixi7LogServices struct {
	programmer func(string) (string, error)
	list       func(context.Context) ([]qdl.DeviceInfo, error)
	open       func(context.Context, qdl.DeviceInfo) (qdl.Transport, error)
	initialize func(context.Context, qdl.Transport, string, io.Writer) (pixi7LogSession, error)
}

func defaultPixi7LogServices() pixi7LogServices {
	return pixi7LogServices{
		programmer: boardProgrammer,
		list:       qdl.ListDevices,
		open:       qdl.OpenSelectedDevice,
		initialize: func(ctx context.Context, transport qdl.Transport, programmer string, out io.Writer) (pixi7LogSession, error) {
			return initializeBoardQualcomm(ctx, transport, programmer, "direct", out, 2*time.Second)
		},
	}
}

var pixi7LogDevicePattern = regexp.MustCompile(`^usb:([0-9]{3}):([0-9]{3}):0$`)

func parsePixi7LogCaptureOptions(args []string) (pixi7LogCaptureOptions, error) {
	var options pixi7LogCaptureOptions
	seen := map[string]bool{}
	for i := 0; i < len(args); i++ {
		name := args[i]
		if name != "--device" && name != "--output" {
			return options, errors.New("private Pixi7 log capture accepts only --device ID and --output NEW_DIR")
		}
		if seen[name] {
			return options, errors.New("duplicate private Pixi7 log capture option")
		}
		seen[name] = true
		i++
		if i >= len(args) || strings.TrimSpace(args[i]) == "" || strings.HasPrefix(args[i], "--") {
			return options, errors.New("missing private Pixi7 log capture value")
		}
		if name == "--device" {
			options.device = args[i]
		} else {
			options.output = args[i]
		}
	}
	match := pixi7LogDevicePattern.FindStringSubmatch(options.device)
	if match == nil || options.output == "" {
		return options, errors.New("Pixi7 log capture needs the explicit USB ID from flash list alcatel-pixi7 and a new output directory")
	}
	bus, _ := strconv.ParseUint(match[1], 10, 16)
	address, _ := strconv.ParseUint(match[2], 10, 16)
	if bus > 255 || address == 0 || address > 255 {
		return options, errors.New("invalid Pixi7 USB ID")
	}
	return options, nil
}

func runPixi7LogCapture(ctx context.Context, args []string, out io.Writer) error {
	options, err := parsePixi7LogCaptureOptions(args)
	if err != nil {
		return err
	}
	root, err := findBoardRoot()
	if err != nil {
		return err
	}
	return capturePixi7Log(ctx, root, options, out, defaultPixi7LogServices())
}

func capturePixi7Log(ctx context.Context, root string, options pixi7LogCaptureOptions, out io.Writer, services pixi7LogServices) error {
	ctx, cancel := context.WithTimeout(ctx, 270*time.Second)
	defer cancel()
	if err := ctx.Err(); err != nil {
		return err
	}
	programmer, err := services.programmer(root)
	if err != nil {
		return err
	}
	directory, err := filepath.Abs(options.output)
	if err != nil {
		return err
	}
	// Mkdir is exclusive: an existing directory, regular file, or symlink is
	// never reused. The collector supplies an already-created parent directory.
	if err := os.Mkdir(directory, 0700); err != nil {
		return fmt.Errorf("create new Pixi7 diagnostic directory: %w", err)
	}
	directoryInfo, err := os.Lstat(directory)
	if err != nil {
		return err
	}
	devices, err := services.list(ctx)
	if err != nil {
		return err
	}
	selected, err := qdl.SelectDevice(devices, options.device)
	if err != nil {
		return err
	}
	if selected.VendorID != 0x05c6 || selected.ProductID != 0x9008 || selected.Interface != 0 ||
		selected.InEndpoint != 0x81 || selected.OutEndpoint != 0x01 {
		return errors.New("selected interface is not the fixed Alcatel EDL profile")
	}
	if selected.AccessError != "" {
		return fmt.Errorf("selected Alcatel interface is inaccessible: %s", selected.AccessError)
	}
	transport, err := services.open(ctx, selected)
	if err != nil {
		return err
	}
	defer transport.Close()
	session, err := services.initialize(ctx, transport, programmer, out)
	if err != nil {
		return err
	}
	fmt.Fprintf(out, "Capturing the fixed retained-kernel diagnostic profile from %s...\n", selected.ID)
	allowed := map[string]int{
		"fingerprint.bin": 492, "prb.bin": 4, "length.bin": 4, "ring.bin": 48,
		"records.bin": 409600, "text.bin": 131072,
		"prb-after.bin": 4, "length-after.bin": 4, "ring-after.bin": 48,
	}
	completed := map[string]bool{}
	if err := session.ReadPixi7Printk(ctx, func(name string, data []byte) error {
		if err := ctx.Err(); err != nil {
			return err
		}
		size, known := allowed[name]
		if !known || len(data) != size || completed[name] {
			return errors.New("unexpected fixed Pixi7 diagnostic file")
		}
		current, err := os.Lstat(directory)
		if err != nil || !current.IsDir() || !os.SameFile(directoryInfo, current) {
			return errors.New("Pixi7 diagnostic output directory changed")
		}
		path := filepath.Join(directory, name)
		file, err := os.OpenFile(path, os.O_WRONLY|os.O_CREATE|os.O_EXCL, 0600)
		if err != nil {
			return err
		}
		n, writeErr := file.Write(data)
		closeErr := file.Close()
		if writeErr != nil || n != len(data) || closeErr != nil {
			// A partial local write is not a completed diagnostic range. Keep
			// earlier completed files, but leave no temporary sidecar behind.
			_ = os.Remove(path)
			if writeErr != nil {
				return writeErr
			}
			if closeErr != nil {
				return closeErr
			}
			return io.ErrShortWrite
		}
		completed[name] = true
		fmt.Fprintf(out, "Captured %s (%d bytes).\n", name, len(data))
		return nil
	}); err != nil {
		return fmt.Errorf("retained Pixi7 diagnostics unavailable; completed files preserved: %w", err)
	}
	if len(completed) != len(allowed) {
		return errors.New("retained Pixi7 diagnostic capture did not complete every fixed file")
	}
	fmt.Fprintf(out, "Captured retained kernel diagnostics in %s.\n", directory)
	return nil
}
