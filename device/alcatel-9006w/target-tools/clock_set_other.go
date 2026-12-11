// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
//go:build !linux || !arm

package main

import "errors"

func setWallClock(seconds int64) error {
	return errors.New("clock setting requires the ARM32 Linux tablet")
}
