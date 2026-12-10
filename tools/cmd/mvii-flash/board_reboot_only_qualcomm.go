// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package main

import (
	"context"
	"errors"
	"fmt"
	"io"
	"time"

	"powerengine/deployment/internal/qdl"
)

func executeBoardRebootQualcomm(ctx context.Context, programmer string, device qdl.DeviceInfo, out io.Writer) error {
	if err := ctx.Err(); err != nil {
		return err
	}
	transport, err := qdl.OpenSelectedDevice(ctx, device)
	if err != nil {
		if errors.Is(err, qdl.ErrDeviceNotFound) {
			return fmt.Errorf("%w: %v", errBoardConnectAgain, err)
		}
		return err
	}
	defer transport.Close()
	fmt.Fprintf(out, "Device: %s\n", device.ID)
	return rebootBoardQualcommTransport(ctx, transport, programmer, out, 2*time.Second)
}

func rebootBoardQualcommTransport(ctx context.Context, transport qdl.Transport, programmer string, out io.Writer, probeTimeout time.Duration) error {
	// Initialization may upload the validated signed programmer into RAM for
	// fresh Sahara. Reboot does not depend on a partition map or image plan.
	session, err := initializeBoardQualcomm(ctx, transport, programmer, "direct", out, probeTimeout)
	if err != nil {
		return err
	}
	return resetBoardQualcommOnly(ctx, session, out)
}

func resetBoardQualcommOnly(ctx context.Context, session interface{ Reset(context.Context) error }, out io.Writer) error {
	if err := ctx.Err(); err != nil {
		return err
	}
	fmt.Fprintln(out, "Requesting normal reboot (--reboot)...")
	// The narrow interface prevents this path from invoking any storage
	// operation. A failed reply is terminal: the target may already be resetting.
	if err := session.Reset(ctx); err != nil {
		return &boardRebootOnlyUnconfirmedError{err: err}
	}
	return nil
}
