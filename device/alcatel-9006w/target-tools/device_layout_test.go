// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package main

import (
	"bytes"
	"encoding/binary"
	"encoding/hex"
	"encoding/json"
	"errors"
	"hash/crc32"
	"io"
	"os"
	"strings"
	"testing"
	"testing/fstest"
)

func modelFixture(t *testing.T) deviceLayout {
	t.Helper()
	data, err := os.ReadFile("../device.json")
	if err != nil {
		t.Fatal(err)
	}
	var source struct {
		ID       string        `json:"id"`
		Identity modelIdentity `json:"identity"`
		Storage  deviceLayout  `json:"storage"`
	}
	if err := json.Unmarshal(data, &source); err != nil {
		t.Fatal(err)
	}
	p := source.Storage
	p.Schema, p.ModelID, p.Identity = "diamond.device-layout.v1", source.ID, source.Identity
	if err := p.validate(); err != nil {
		t.Fatal(err)
	}
	return p
}

func guidBytes(t *testing.T, value string) []byte {
	t.Helper()
	data, err := hex.DecodeString(strings.ReplaceAll(value, "-", ""))
	if err != nil || len(data) != 16 {
		t.Fatal("bad fixture GUID", err)
	}
	data[0], data[1], data[2], data[3] = data[3], data[2], data[1], data[0]
	data[4], data[5] = data[5], data[4]
	data[6], data[7] = data[7], data[6]
	return data
}

func modelGPTFixture(t *testing.T, p deviceLayout, unit byte) ([]byte, []byte) {
	t.Helper()
	array := make([]byte, p.GPT.Count*p.GPT.EntrySize)
	for _, part := range p.Partitions {
		e := array[(part.Number-1)*p.GPT.EntrySize : part.Number*p.GPT.EntrySize]
		copy(e, guidBytes(t, part.TypeGUID))
		e[16], e[31] = unit, byte(part.Number)
		binary.LittleEndian.PutUint64(e[32:], part.Start)
		binary.LittleEndian.PutUint64(e[40:], part.Start+part.Sectors-1)
		binary.LittleEndian.PutUint64(e[48:], part.Attributes)
		for i, c := range []byte(part.Name) {
			e[56+i*2] = c
		}
	}
	header := func(current, alternate, arrayLBA uint64) []byte {
		h := make([]byte, 512)
		copy(h, "EFI PART")
		binary.LittleEndian.PutUint32(h[8:], uint32(p.GPT.Revision))
		binary.LittleEndian.PutUint32(h[12:], uint32(p.GPT.HeaderSize))
		binary.LittleEndian.PutUint64(h[24:], current)
		binary.LittleEndian.PutUint64(h[32:], alternate)
		binary.LittleEndian.PutUint64(h[40:], p.GPT.First)
		binary.LittleEndian.PutUint64(h[48:], p.GPT.Last)
		h[56], h[71] = unit, 99
		binary.LittleEndian.PutUint64(h[72:], arrayLBA)
		binary.LittleEndian.PutUint32(h[80:], uint32(p.GPT.Count))
		binary.LittleEndian.PutUint32(h[84:], uint32(p.GPT.EntrySize))
		binary.LittleEndian.PutUint32(h[88:], crc32.ChecksumIEEE(array))
		binary.LittleEndian.PutUint32(h[16:], crc32.ChecksumIEEE(h[:p.GPT.HeaderSize]))
		return h
	}
	primary := make([]byte, (p.GPT.PrimaryArray+(uint64(len(array))+511)/512)*512)
	primary[510], primary[511], primary[450] = 0x55, 0xaa, 0xee
	copy(primary[512:], header(1, p.DiskSectors-1, p.GPT.PrimaryArray))
	copy(primary[p.GPT.PrimaryArray*512:], array)
	backup := make([]byte, (p.DiskSectors-p.GPT.BackupArray)*512)
	copy(backup, array)
	copy(backup[len(backup)-512:], header(p.DiskSectors-1, 1, p.GPT.BackupArray))
	return primary, backup
}

func repairModelFixtureCRC(p deviceLayout, data []byte, backup bool) {
	headerAt, arrayAt := 512, int(p.GPT.PrimaryArray*512)
	if backup {
		headerAt, arrayAt = len(data)-512, 0
	}
	h := data[headerAt : headerAt+512]
	array := data[arrayAt : arrayAt+int(p.GPT.Count*p.GPT.EntrySize)]
	binary.LittleEndian.PutUint32(h[88:], crc32.ChecksumIEEE(array))
	clear(h[16:20])
	binary.LittleEndian.PutUint32(h[16:], crc32.ChecksumIEEE(h[:p.GPT.HeaderSize]))
}

type modelDiskFixture struct {
	p               deviceLayout
	primary, backup []byte
	reads           []int64
	closed          bool
}

func (f *modelDiskFixture) ReadAt(out []byte, at int64) (int, error) {
	f.reads = append(f.reads, at)
	var data []byte
	switch at {
	case 0:
		data = f.primary
	case int64(f.p.GPT.BackupArray * 512):
		data = f.backup
	default:
		return 0, errors.New("read outside fixed GPT regions")
	}
	if len(data) < len(out) {
		return copy(out, data), io.ErrUnexpectedEOF
	}
	return copy(out, data[:len(out)]), nil
}
func (f *modelDiskFixture) Close() error { f.closed = true; return nil }

func modelSysfsFixture(t *testing.T, p deviceLayout) fstest.MapFS {
	t.Helper()
	data, err := json.Marshal(p)
	if err != nil {
		t.Fatal(err)
	}
	result := fstest.MapFS{}
	for key, value := range map[string]string{
		deviceLayoutPath: string(data), "proc/device-tree/compatible": "alcatel,9006w\x00qcom,msm8916\x00",
		"sys/devices/soc0/soc_id": "206\n", "sys/class/block/mmcblk0/removable": "0\n",
		"sys/class/block/mmcblk0/size": "15269888\n", "sys/class/block/mmcblk0/dev": "179:0\n",
		"sys/class/block/mmcblk0/uevent": "DEVNAME=mmcblk0\nDEVTYPE=disk\nMAJOR=179\nMINOR=0\n",
	} {
		result[key] = &fstest.MapFile{Data: []byte(value), Mode: 0600}
	}
	return result
}

func TestModelGPTAcceptsDistinctUnitsWithoutSharingTheirUUIDs(t *testing.T) {
	p := modelFixture(t)
	for _, unit := range []byte{1, 97} {
		first, last := modelGPTFixture(t, p, unit)
		disk := &modelDiskFixture{p: p, primary: first, backup: last}
		if err := checkDeviceLayout(modelSysfsFixture(t, p), func(name string, major, minor uint64) (bootlogBlock, error) {
			if name != "mmcblk0" || major != 179 || minor != 0 {
				t.Fatal("unverified block device open")
			}
			return disk, nil
		}); err != nil {
			t.Fatal(err)
		}
		if !disk.closed || len(disk.reads) != 2 || len(first)+len(last) != 22528 {
			t.Fatal("GPT read bounds or close differed")
		}
	}
}

func TestModelGPTRejectsRepairedCRCLayoutChanges(t *testing.T) {
	p := modelFixture(t)
	for name, change := range map[string]func([]byte){
		"partition start": func(b []byte) { b[2*512+32] ^= 1 },
		"partition name":  func(b []byte) { b[2*512+56] = 'X' },
		"partition type":  func(b []byte) { b[2*512] ^= 1 },
		"attributes":      func(b []byte) { b[2*512+48] ^= 1 },
		"duplicate uuid":  func(b []byte) { copy(b[2*512+128+16:2*512+128+32], b[2*512+16:2*512+32]) },
	} {
		t.Run(name, func(t *testing.T) {
			data, _ := modelGPTFixture(t, p, 1)
			change(data)
			repairModelFixtureCRC(p, data, false)
			if _, err := verifyModelGPT(data, 0, 1, p); err == nil {
				t.Fatal("accepted modified GPT despite valid CRC")
			}
		})
	}
}

func TestModelGPTRejectsCorruptOrDisagreeingCopies(t *testing.T) {
	p := modelFixture(t)
	for _, kind := range []string{"header", "array", "pair", "short-read"} {
		t.Run(kind, func(t *testing.T) {
			first, last := modelGPTFixture(t, p, 1)
			switch kind {
			case "header":
				first[512+16] ^= 1
			case "array":
				last[20] ^= 1
			case "pair":
				_, last = modelGPTFixture(t, p, 2)
			case "short-read":
				last = last[:len(last)-1]
			}
			disk := &modelDiskFixture{p: p, primary: first, backup: last}
			if err := checkDeviceLayout(modelSysfsFixture(t, p), func(string, uint64, uint64) (bootlogBlock, error) {
				return disk, nil
			}); err == nil || !disk.closed {
				t.Fatal("accepted invalid live table or leaked descriptor")
			}
		})
	}
}

func TestModelIdentityFailureNeverOpensDevice(t *testing.T) {
	p := modelFixture(t)
	for path, value := range map[string]string{
		"proc/device-tree/compatible": "qcom,msm8916\x00", "sys/devices/soc0/soc_id": "239\n",
		"sys/class/block/mmcblk0/removable": "1\n", "sys/class/block/mmcblk0/size": "15269889\n",
		"sys/class/block/mmcblk0/dev": "179:1\n",
	} {
		t.Run(path, func(t *testing.T) {
			files := modelSysfsFixture(t, p)
			files[path].Data = []byte(value)
			if err := checkDeviceLayout(files, func(string, uint64, uint64) (bootlogBlock, error) {
				t.Fatal("opened a device after identity mismatch")
				return nil, errors.New("unreachable")
			}); err == nil {
				t.Fatal("accepted changed identity")
			}
		})
	}
}

func TestModelJSONRejectsDuplicateUnknownAndUnitFields(t *testing.T) {
	p := modelFixture(t)
	for _, insertion := range []string{`"model_id":"other",`, `"disk_guid":"fake",`, `"unknown":null,`} {
		files := modelSysfsFixture(t, p)
		files[deviceLayoutPath].Data = bytes.Replace(files[deviceLayoutPath].Data, []byte("{"), []byte("{"+insertion), 1)
		if _, err := readDeviceLayout(files); err == nil {
			t.Fatal("accepted malformed model JSON", insertion)
		}
	}
	files := modelSysfsFixture(t, p)
	files[deviceLayoutPath].Data = bytes.Replace(files[deviceLayoutPath].Data, []byte(`"gpt":{`), []byte(`"gpt":{"entry_count":35,`), 1)
	if _, err := readDeviceLayout(files); err == nil {
		t.Fatal("accepted duplicate nested GPT field")
	}
}
