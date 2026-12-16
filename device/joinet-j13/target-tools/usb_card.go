// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package main

import (
	"encoding/hex"
	"os"
	"path/filepath"
	"strconv"
	"strings"
)

// A name can be reused immediately after removal. Keep the CID in memory
// so a newly inserted card cannot inherit consent from the previous one.
type sdCard struct{ path, cid string }

// The stock GS702C fstab identifies this host as sd-ext. Neither Android's
// internal "sdcard" on actj nor the private storage on actd is removable.
func externalSD(sys, mountInfo string, node func(string, uint64, uint64) (string, error)) sdCard {
	slot := filepath.Join(sys, "devices/platform/asoc-mmc0.0/mmc_host/mmc0")
	disks, err := filepath.Glob(filepath.Join(sys, "class/block/mmcblk*"))
	if err != nil || len(disks) == 0 {
		return sdCard{}
	}
	var card sdCard
	for _, disk := range disks {
		name := filepath.Base(disk)
		if _, err := strconv.ParseUint(strings.TrimPrefix(name, "mmcblk"), 10, 8); err != nil {
			continue // partitions and special areas
		}
		dev, err := filepath.EvalSymlinks(filepath.Join(disk, "device"))
		// The Actions 3.4 driver names the external card "sd_card" under
		// mmc0. Other MMC drivers use the host:address form.
		cardName := filepath.Base(dev)
		if err != nil || filepath.Dir(dev) != slot ||
			(cardName != "sd_card" && !strings.HasPrefix(cardName, "mmc0:")) || field(dev+"/type") != "SD" {
			continue
		}
		if _, err := os.Stat(disk + "/partition"); !os.IsNotExist(err) || card.path != "" {
			return sdCard{}
		}
		cid := field(dev + "/cid")
		if data, err := hex.DecodeString(cid); err != nil || len(data) != 16 {
			return sdCard{}
		}
		size, err := strconv.ParseUint(field(disk+"/size"), 10, 64)
		if err != nil || size == 0 {
			return sdCard{}
		}
		major, minor, ok := strings.Cut(field(disk+"/dev"), ":")
		n, err := strconv.ParseUint(minor, 10, 8)
		if !ok || major != "179" || err != nil {
			return sdCard{}
		}
		path, err := node(name, 179, n)
		if err != nil || path == "" {
			return sdCard{}
		}
		card = sdCard{path, cid}
	}
	if card.path == "" {
		return sdCard{}
	}
	// Refuse sharing if any MMC filesystem is mounted, including partitions
	// and bind mounts whose source path may differ from the device node.
	mounts, err := os.ReadFile(mountInfo)
	if err != nil || len(mounts) == 0 {
		return sdCard{}
	}
	for _, line := range strings.Split(strings.TrimSpace(string(mounts)), "\n") {
		f := strings.Fields(line)
		if len(f) < 6 || strings.HasPrefix(f[2], "179:") {
			return sdCard{}
		}
	}
	return card
}
