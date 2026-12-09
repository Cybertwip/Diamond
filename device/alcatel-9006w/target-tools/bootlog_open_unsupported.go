//go:build !linux

// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package main

import "errors"

func openBootlogBlock(string, uint64, uint64) (bootlogBlock, error) {
	return nil, errors.New("saved Alcatel console reads require the Linux target")
}
