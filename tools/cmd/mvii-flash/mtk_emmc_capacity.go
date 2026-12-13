// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package main

import (
	"encoding/binary"
	"fmt"
	"hash/crc32"
	"math"
	"time"
)

const (
	mtkFeedFrameUserCapacity     = 0x000b
	mtkFeedFrameUserCapacityData = 0x8007
)

// emmcUserSectors asks the running loader for the eMMC USER area only.
// Never substitute a reference capacity when a device cannot report one.
func (c *mtkSerialClient) emmcUserSectors(seq uint32) (uint64, uint32, error) {
	if err := c.writeMTKFeedFrame(mtkFeedFrameUserCapacity, seq, nil); err != nil {
		return 0, seq, fmt.Errorf("request J36 eMMC capacity: %w", err)
	}
	next := seq + 1
	// This command has exactly one reply. Check its declared length before
	// requesting any payload bytes from the transport.
	timeout := envDuration("MVII_MTK_FEED_ACK_TIMEOUT", 30*time.Second)
	header, err := c.readN(mtkFeedHeaderSize, timeout)
	if err != nil {
		return 0, next, fmt.Errorf("read J36 eMMC capacity: %w", err)
	}
	frame, length, checksum, err := parseMTKFeedFrameHeader(header)
	if err != nil {
		return 0, next, fmt.Errorf("invalid J36 capacity header: %w", err)
	}
	if frame.Seq != seq {
		return 0, next, fmt.Errorf("J36 capacity response sequence %d, expected %d", frame.Seq, seq)
	}
	capacityFrame := frame.Type == mtkFeedFrameUserCapacityData && length == 16
	// send_status() limits errors to a 32-bit code and 128 bytes of text.
	errorFrame := frame.Type == mtkFeedFrameError && length >= 4 && length <= 132
	if !capacityFrame && !errorFrame {
		return 0, next, fmt.Errorf("invalid J36 capacity response (type 0x%x, %d bytes)", frame.Type, length)
	}
	body, err := c.readN(int(length), timeout)
	if err != nil {
		return 0, next, fmt.Errorf("read J36 capacity response: %w", err)
	}
	if len(body) != int(length) || crc32.ChecksumIEEE(body) != checksum {
		return 0, next, fmt.Errorf("incomplete or corrupt J36 capacity response")
	}
	if errorFrame {
		status, message := parseMTKFeedStatus(body)
		return 0, next, fmt.Errorf("MVIIFlash rejected the eMMC capacity query (0x%x %s). Use the current J36 loader", status, message)
	}
	le := binary.LittleEndian
	if status := le.Uint32(body); status != 0 {
		return 0, next, fmt.Errorf("J36 eMMC capacity unavailable (status 0x%x)", status)
	}
	size := le.Uint32(body[4:])
	sectors := le.Uint64(body[8:])
	// SEC_COUNT is a 32-bit field in EXT_CSD, returned widened on the wire.
	if size != mtkSerialBlockSize || sectors == 0 || sectors > math.MaxUint32 {
		return 0, next, fmt.Errorf("invalid J36 eMMC capacity of %d sectors × %d bytes", sectors, size)
	}
	return sectors, next, nil
}
