// SPDX-License-Identifier: BSD-3-Clause
// Copyright (c) 2025, Maksim Paimushkin <maxim.paymushkin.development@gmail.com>
// Copyright (c) 2026, Cybertwip contributors.

package qdl

import (
	"encoding/binary"
	"errors"
	"fmt"
	"hash/crc32"
	"io"
	"math"
	"os"
	"strconv"
)

const sparseMagic = 0xed26ff3a

type sparseChunk struct {
	typ      uint16
	offset   int64
	length   uint64
	fill     uint32
	checksum uint32
}

func imageIsSparse(path string) (bool, error) {
	f, err := os.Open(path)
	if err != nil {
		return false, err
	}
	defer f.Close()
	var b [4]byte
	n, err := io.ReadFull(f, b[:])
	if (err == io.EOF || err == io.ErrUnexpectedEOF) && n < 4 {
		return false, nil
	}
	if err != nil {
		return false, err
	}
	return binary.LittleEndian.Uint32(b[:]) == sparseMagic, nil
}

func expandSparse(base Operation) ([]Operation, error) {
	start, numeric := numericSector(base.StartSector)
	if !numeric {
		return nil, errors.New("sparse programming requires an explicit numeric start_sector")
	}
	f, err := os.Open(base.Filename)
	if err != nil {
		return nil, err
	}
	defer f.Close()
	st, err := f.Stat()
	if err != nil {
		return nil, err
	}
	header := make([]byte, 28)
	if _, err := io.ReadFull(f, header); err != nil {
		return nil, fmt.Errorf("sparse header: %w", err)
	}
	if binary.LittleEndian.Uint32(header) != sparseMagic || binary.LittleEndian.Uint16(header[4:]) != 1 {
		return nil, errors.New("unsupported Android sparse version or magic")
	}
	fileHeader, chunkHeader := uint64(binary.LittleEndian.Uint16(header[8:])), uint64(binary.LittleEndian.Uint16(header[10:]))
	blockSize := uint64(binary.LittleEndian.Uint32(header[12:]))
	totalBlocks, totalChunks := uint64(binary.LittleEndian.Uint32(header[16:])), uint64(binary.LittleEndian.Uint32(header[20:]))
	checksum := binary.LittleEndian.Uint32(header[24:])
	if fileHeader < 28 || chunkHeader < 12 || blockSize == 0 || blockSize%base.SectorSize != 0 || totalBlocks == 0 || totalChunks == 0 || totalChunks > 1000000 {
		return nil, errors.New("invalid sparse header sizes, blocks, or chunk count")
	}
	if totalBlocks > math.MaxInt64/blockSize {
		return nil, errors.New("sparse expanded size overflow")
	}
	expandedSize := totalBlocks * blockSize
	if base.NumSectors != 0 && expandedSize/base.SectorSize > base.NumSectors {
		return nil, errors.New("sparse expanded image exceeds XML partition range")
	}
	if expandedSize/base.SectorSize > math.MaxUint64-start {
		return nil, errors.New("sparse target sector range overflow")
	}
	position, expanded := fileHeader, uint64(0)
	var chunks []sparseChunk
	var ops []Operation
	needsChecksum := checksum != 0
	for i := uint64(0); i < totalChunks; i++ {
		if position > uint64(st.Size()) || chunkHeader > uint64(st.Size())-position {
			return nil, fmt.Errorf("sparse chunk %d header is truncated", i)
		}
		var h [12]byte
		if _, err := f.ReadAt(h[:], int64(position)); err != nil {
			return nil, err
		}
		typ := binary.LittleEndian.Uint16(h[:])
		blocks := uint64(binary.LittleEndian.Uint32(h[4:]))
		total := uint64(binary.LittleEndian.Uint32(h[8:]))
		if total < chunkHeader || total > uint64(st.Size())-position {
			return nil, fmt.Errorf("sparse chunk %d payload is truncated", i)
		}
		if blocks > math.MaxInt64/blockSize {
			return nil, errors.New("sparse chunk expanded size overflow")
		}
		length := blocks * blockSize
		if length > expandedSize-expanded {
			return nil, errors.New("sparse chunks exceed header block count")
		}
		chunk := sparseChunk{typ: typ, offset: int64(position + chunkHeader), length: length}
		payload := total - chunkHeader
		switch typ {
		case 0xcac1:
			if length == 0 || payload != length {
				return nil, fmt.Errorf("sparse RAW chunk %d has invalid length", i)
			}
		case 0xcac2:
			if length == 0 || payload != 4 {
				return nil, fmt.Errorf("sparse FILL chunk %d has invalid length", i)
			}
			var b [4]byte
			if _, err := f.ReadAt(b[:], chunk.offset); err != nil {
				return nil, err
			}
			chunk.fill = binary.LittleEndian.Uint32(b[:])
		case 0xcac3:
			if payload != 0 {
				return nil, errors.New("sparse DONT_CARE chunk contains payload")
			}
		case 0xcac4:
			if blocks != 0 || payload != 4 {
				return nil, errors.New("invalid sparse CRC32 chunk")
			}
			var b [4]byte
			if _, err := f.ReadAt(b[:], chunk.offset); err != nil {
				return nil, err
			}
			chunk.checksum = binary.LittleEndian.Uint32(b[:])
			needsChecksum = true
		default:
			return nil, fmt.Errorf("unsupported sparse chunk type 0x%x", typ)
		}
		chunks = append(chunks, chunk)
		if typ == 0xcac1 || typ == 0xcac2 {
			op := base
			op.StartSector = strconv.FormatUint(start+expanded/base.SectorSize, 10)
			op.NumSectors = length / base.SectorSize
			op.DataBytes = length
			op.FileOffset = uint64(chunk.offset)
			if typ == 0xcac2 {
				value := chunk.fill
				op.FillValue = &value
				op.FileOffset = 0
			}
			ops = append(ops, op)
		}
		expanded += length
		position += total
	}
	if expanded != expandedSize {
		return nil, errors.New("sparse chunks do not match header block count")
	}
	if position != uint64(st.Size()) {
		return nil, errors.New("unexpected trailing data after sparse image")
	}
	if needsChecksum {
		if err := validateSparseChecksum(f, chunks, checksum); err != nil {
			return nil, err
		}
	}
	return ops, nil
}

func validateSparseChecksum(f *os.File, chunks []sparseChunk, expected uint32) error {
	h := crc32.NewIEEE()
	buf := make([]byte, 1024*1024)
	for _, chunk := range chunks {
		if chunk.typ == 0xcac4 {
			if h.Sum32() != chunk.checksum {
				return errors.New("sparse CRC32 chunk checksum mismatch")
			}
			continue
		}
		if chunk.typ == 0xcac2 {
			for i := 0; i < len(buf); i += 4 {
				binary.LittleEndian.PutUint32(buf[i:], chunk.fill)
			}
		} else if chunk.typ == 0xcac3 {
			clear(buf)
		}
		for offset := uint64(0); offset < chunk.length; {
			n := uint64(len(buf))
			if n > chunk.length-offset {
				n = chunk.length - offset
			}
			if chunk.typ == 0xcac1 {
				if _, err := f.ReadAt(buf[:n], chunk.offset+int64(offset)); err != nil {
					return err
				}
			}
			h.Write(buf[:n])
			offset += n
		}
	}
	if expected != 0 && h.Sum32() != expected {
		return errors.New("sparse image checksum mismatch")
	}
	return nil
}
