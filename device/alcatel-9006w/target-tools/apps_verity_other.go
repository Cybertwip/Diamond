// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
//go:build !linux

package main

import (
	"fmt"
	"io"
)

func openAppsVerity(device, blocks, root, salt, sectors string, output io.Writer) error {
	return fmt.Errorf("apps verity requires Linux ARM32")
}
func closeAppsVerity(root string) error { return fmt.Errorf("apps verity requires Linux ARM32") }
