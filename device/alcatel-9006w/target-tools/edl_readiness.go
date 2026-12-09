// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
// Copyright (c) 2026, Cybertwip contributors.

package main

import (
	"errors"
	"fmt"
	"io/fs"
	"strings"
)

const (
	edlReadyPath      = "sys/kernel/diamond_edl/ready"
	edlReadyABI       = "msm8916-scm-edl-v1"
	edlReadyABIv2     = "msm8916-scm-edl-v2"
	stockEDLRelease   = "3.10.49-gae251e7"
	kernelReleasePath = "proc/sys/kernel/osrelease"
)

// The SoC identity alone says nothing about the kernel's restart handler.
// Unmodified mainline ignores RESTART2("edl") and performs an ordinary restart.
// New kernels must expose the registered Diamond handler's readiness ABI.
// Preserve the specifically inspected stock kernel's established command path,
// without treating every Android 3.10 kernel as equivalent.
func identifyEDLHandler(files fs.FS) (string, error) {
	data, err := readAttribute(files, edlReadyPath)
	if err == nil {
		abi := strings.TrimSpace(string(data))
		if abi != edlReadyABI && abi != edlReadyABIv2 {
			return "", fmt.Errorf("edl refused: /%s reports %s; expected %s or %s", edlReadyPath, quoted(data), edlReadyABI, edlReadyABIv2)
		}
		return "/" + edlReadyPath + "=" + abi + " (registered kernel handler; hardware roundtrip not established)", nil
	}
	if !errors.Is(err, fs.ErrNotExist) {
		return "", fmt.Errorf("edl refused: cannot validate kernel handler at /%s: %w", edlReadyPath, err)
	}
	data, err = readAttribute(files, kernelReleasePath)
	if err != nil {
		return "", fmt.Errorf("edl refused: kernel handler readiness is absent and the legacy kernel release cannot be verified: %w", err)
	}
	if strings.TrimSpace(string(data)) == stockEDLRelease {
		return "inspected 9006W stock kernel " + stockEDLRelease + " (vendor edl restart path)", nil
	}
	return "", fmt.Errorf("edl refused: kernel %s has no registered Diamond EDL handler; require /%s=%s. No restart was requested", quoted(data), edlReadyPath, edlReadyABI)
}
