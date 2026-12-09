// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
//go:build !linux || !arm

package main

import (
	"errors"
	"io"
)

func bootKeys(output io.Writer) error {
	return errors.New("boot keys require ARM32 Linux on the tablet")
}
