// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package main

import (
	"os"
	"path/filepath"
	"strings"
)

// A card may contain a filesystem directly or a partition table. Never
// probe the parent as a volume if the kernel found any partitions.
func sdVolumes(block string) (string, []string) {
	card := filepath.Join(block, "mmcblk1")
	kind, err := os.ReadFile(filepath.Join(card, "device/type"))
	if err != nil || strings.TrimSpace(string(kind)) != "SD" {
		return "", nil
	}
	seq, err := os.ReadFile(filepath.Join(card, "diskseq"))
	if err != nil || len(seq) == 0 {
		return "", nil
	}
	entries, err := os.ReadDir(card)
	if err != nil {
		return "", nil
	}
	var volumes []string
	for _, entry := range entries {
		name := entry.Name()
		suffix, ok := strings.CutPrefix(name, "mmcblk1p")
		if !ok || suffix == "" || strings.Trim(suffix, "0123456789") != "" {
			continue
		}
		if _, err := os.Stat(filepath.Join(card, name, "partition")); err != nil {
			return "", nil
		}
		volumes = append(volumes, name)
	}
	if len(volumes) == 0 {
		volumes = []string{"mmcblk1"}
	}
	return strings.TrimSpace(string(seq)), volumes
}
