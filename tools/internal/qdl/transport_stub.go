//go:build !libusb || !cgo || (!linux && !darwin && !windows)

// SPDX-License-Identifier: BSD-3-Clause
// Copyright (c) 2026 the Diamond project and contributors.

package qdl

import "context"

func USBAvailable() bool { return false }

func ListDevices(ctx context.Context) ([]DeviceInfo, error) {
	if err := ctx.Err(); err != nil {
		return nil, err
	}
	return nil, ErrUSBUnavailable
}

func OpenDevice(ctx context.Context, selector string) (Transport, error) {
	if err := ctx.Err(); err != nil {
		return nil, err
	}
	return nil, ErrUSBUnavailable
}

func OpenSelectedDevice(ctx context.Context, expected DeviceInfo) (Transport, error) {
	if err := ctx.Err(); err != nil {
		return nil, err
	}
	return nil, ErrUSBUnavailable
}
