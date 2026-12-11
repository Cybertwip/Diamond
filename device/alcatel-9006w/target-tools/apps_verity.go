// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package main

import (
	"encoding/binary"
	"fmt"
	"regexp"
	"strconv"
)

const (
	appsVerityName  = "diamond-apps-verity"
	appsDMHeader    = 312 // Linux uapi linux/dm-ioctl.h, ARM EABI
	appsDMTarget    = 40
	appsDMReadOnly  = 1
	appsDMActive    = 1 << 5
	appsDMSuspended = 1 << 1
	appsDMCreate    = 3
	appsDMRemove    = 4
	appsDMResume    = 6
	appsDMStatus    = 7
	appsDMTableLoad = 9
)

var appsRawPartition = regexp.MustCompile(`^/dev/mmcblk[0-9]+p[1-9][0-9]*$`)
var appsDMNode = regexp.MustCompile(`^dm-[0-9]+$`)
var appsDecimal = regexp.MustCompile(`^[1-9][0-9]{0,9}$`)
var appsDeviceNumber = regexp.MustCompile(`^[0-9]+:[0-9]+$`)

func appsVerityGeometry(data, sectors string) (uint64, uint64, error) {
	if !appsDecimal.MatchString(data) || !appsDecimal.MatchString(sectors) {
		return 0, 0, fmt.Errorf("invalid apps verity geometry")
	}
	n, e1 := strconv.ParseUint(data, 10, 64)
	capacity, e2 := strconv.ParseUint(sectors, 10, 64)
	if e1 != nil || e2 != nil || n < 2 || n > 524288 || capacity > 4194304 {
		return 0, 0, fmt.Errorf("invalid apps verity geometry")
	}
	tree := uint64(0)
	for count := n; count > 1; {
		count = (count + 127) / 128
		tree += count
	}
	if (n+tree)*8 > capacity {
		return 0, 0, fmt.Errorf("apps verity tree exceeds the pinned partition")
	}
	return n, capacity, nil
}

func appsDMBuffer(size int, root string, command, flags uint32) []byte {
	b := make([]byte, size)
	binary.LittleEndian.PutUint32(b[0:4], 4) // minimum compatible v4 interface
	binary.LittleEndian.PutUint32(b[12:16], uint32(size))
	binary.LittleEndian.PutUint32(b[16:20], appsDMHeader)
	binary.LittleEndian.PutUint32(b[28:32], flags)
	if command == appsDMCreate {
		copy(b[48:176], appsVerityName)
	}
	copy(b[176:305], "DIAMOND-VERITY-"+root)
	return b
}

func appsDMTable(device string, n uint64, root, salt string) ([]byte, error) {
	if !appsDeviceNumber.MatchString(device) || n < 2 || n > 524288 || !appsHex(root) || !appsHex(salt) {
		return nil, fmt.Errorf("invalid apps verity table arguments")
	}
	// v1, same read-only partition as data/hash device, no optional modes.
	// Default dm-verity policy returns EIO on corrupted data; never ignore
	// corruption, skip zero blocks, or check blocks only once.
	params := fmt.Sprintf("1 %s %s 4096 4096 %d %d sha256 %s %s", device, device, n, n, root, salt)
	specSize := (appsDMTarget + len(params) + 1 + 7) &^ 7
	b := appsDMBuffer(appsDMHeader+specSize, root, appsDMTableLoad, appsDMReadOnly)
	binary.LittleEndian.PutUint32(b[20:24], 1)
	target := b[appsDMHeader:]
	binary.LittleEndian.PutUint64(target[8:16], n*8)
	binary.LittleEndian.PutUint32(target[20:24], uint32(specSize))
	copy(target[24:40], "verity")
	copy(target[40:], params)
	return b, nil
}
