// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package main

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"errors"
	"fmt"
	"io"
	"os"
	"path/filepath"

	"powerengine/deployment/internal/qdl"
)

// A reset may already have happened when its USB reply is lost. This error
// terminates discovery; callers must never reconnect and issue it a second time.
type boardRebootOnlyUnconfirmedError struct{ err error }

func (e *boardRebootOnlyUnconfirmedError) Error() string {
	return fmt.Sprintf("reboot-only request may have been sent but was not acknowledged: %v; no automatic retry", e.err)
}
func (e *boardRebootOnlyUnconfirmedError) Unwrap() error { return e.err }

func executeBoardReboot(ctx context.Context, root string, o boardOptions, out io.Writer, svc boardServices) error {
	if o.action != "reboot" || !o.reboot || o.packageDir != "" {
		return errors.New("reboot-only requires <board> --reboot with no image action or package")
	}
	if err := ctx.Err(); err != nil {
		return err
	}
	fmt.Fprintf(out, "Board: %s\nOperation: normal reboot only; no image or partition writes\n", o.board)
	if o.dryRun {
		fmt.Fprintln(out, "Dry run passed. No firmware package is required. No device was opened or modified.")
		return nil
	}
	var err error
	switch o.board {
	case "alcatel-pixi7":
		programmer, cleanup, prepareErr := prepareBoardRebootProgrammer(root)
		if prepareErr != nil {
			return prepareErr
		}
		defer cleanup()
		err = waitAndRebootBoardQualcomm(ctx, o, programmer, out, svc)
	case "j36-ultra":
		err = waitAndRebootBoardMTK(ctx, o, out, svc)
	default:
		return fmt.Errorf("unsupported reboot board %q", o.board)
	}
	if err != nil {
		return err
	}
	fmt.Fprintln(out, "Normal reboot request acknowledged. No image was flashed.")
	return nil
}

// The source checkout carries the signed OEM programmer. Freeze its exact
// verified bytes before waiting, independently of any generated image package.
func prepareBoardRebootProgrammer(root string) (string, func(), error) {
	source := filepath.Join(root, "device/alcatel-9006w/firehose/prog_firehose.mbn")
	data, _, err := readBoardFile(source, 16*1024*1024)
	if err != nil {
		return "", func() {}, fmt.Errorf("read bundled Alcatel programmer: %w", err)
	}
	digest := sha256.Sum256(data)
	if hex.EncodeToString(digest[:]) != alcatelProgrammerSHA256 {
		return "", func() {}, errors.New("the Alcatel OEM programmer differs from the recorded board profile; no device was opened")
	}
	directory, err := os.MkdirTemp("", "diamond-reboot-")
	if err != nil {
		return "", func() {}, err
	}
	cleanup := func() { _ = os.RemoveAll(directory) }
	path := filepath.Join(directory, "prog_firehose.mbn")
	if err := os.WriteFile(path, data, 0400); err != nil {
		cleanup()
		return "", func() {}, err
	}
	return path, cleanup, nil
}

func waitAndRebootBoardMTK(ctx context.Context, o boardOptions, out io.Writer, svc boardServices) error {
	if svc.listMTK == nil || svc.rebootMTK == nil {
		return errors.New("J36 reboot transport is unavailable")
	}
	fmt.Fprintln(out, "Release boot-mode buttons. Waiting for J36 download mode or a reboot-capable resident MVIIFlash loader. Ctrl+C cancels.")
	seen := map[string]boardMTKDevice{}
	for {
		if err := ctx.Err(); err != nil {
			return err
		}
		devices, err := svc.listMTK()
		if err != nil {
			return err
		}
		device, err := selectBoardMTK(devices, o.device)
		if err != nil && !errors.Is(err, errBoardDeviceAbsent) {
			return err
		}
		if err == nil {
			if previous, ok := seen[device.ID]; ok && previous != device {
				return errors.New("selected J36 USB identity changed; no reboot was requested")
			}
			seen[device.ID] = device
			if err := ctx.Err(); err != nil {
				return err
			}
			err = svc.rebootMTK(ctx, device, out)
			var unconfirmed *boardRebootOnlyUnconfirmedError
			if errors.As(err, &unconfirmed) || !errors.Is(err, errBoardConnectAgain) {
				return err
			}
		}
		if err := boardPoll(ctx); err != nil {
			return err
		}
	}
}

func waitAndRebootBoardQualcomm(ctx context.Context, o boardOptions, programmer string, out io.Writer, svc boardServices) error {
	if svc.listQDL == nil || svc.rebootQDL == nil {
		return errors.New("Alcatel reboot transport is unavailable")
	}
	printBoardWaiting(out, o.board, o.device)
	seen := map[string]qdl.DeviceInfo{}
	for {
		if err := ctx.Err(); err != nil {
			return err
		}
		devices, err := svc.listQDL(ctx)
		if err != nil {
			return err
		}
		device, err := qdl.SelectDevice(devices, o.device)
		if err != nil && !errors.Is(err, qdl.ErrDeviceNotFound) {
			return err
		}
		if err == nil {
			if previous, ok := seen[device.ID]; ok && previous != device {
				return fmt.Errorf("%w: %s", qdl.ErrDeviceChanged, device.ID)
			}
			seen[device.ID] = device
			if err := ctx.Err(); err != nil {
				return err
			}
			err = svc.rebootQDL(ctx, programmer, device, out)
			var unconfirmed *boardRebootOnlyUnconfirmedError
			if errors.As(err, &unconfirmed) || !errors.Is(err, errBoardConnectAgain) {
				return err
			}
		}
		if err := boardPoll(ctx); err != nil {
			return err
		}
	}
}
