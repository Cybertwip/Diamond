// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package main

import (
	"encoding/binary"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"testing"
)

func TestMTKEmmcUserSectors(t *testing.T) {
	const seq = 0x23456789
	payload := func(status, size uint32, sectors uint64) []byte {
		data := make([]byte, 16)
		binary.LittleEndian.PutUint32(data, status)
		binary.LittleEndian.PutUint32(data[4:], size)
		binary.LittleEndian.PutUint64(data[8:], sectors)
		return data
	}
	valid := payload(0, 512, 0x3a4000)
	for _, tc := range []struct {
		name string
		kind uint16
		id   uint32
		data []byte
		want uint64
	}{
		{"success", 0x8007, seq, valid, 0x3a4000},
		{"legacy", mtkFeedFrameError, seq, append([]byte{1, 16, 0, 0}, "unknown M7F1 frame"...), 0},
		{"missing error code", mtkFeedFrameError, seq, nil, 0},
		{"corrupt checksum", 0x8007, seq, valid, 0},
		{"wrong response", mtkFeedFrameAck, seq, valid, 0},
		{"stale sequence", 0x8007, seq - 1, valid, 0},
		{"truncated", 0x8007, seq, valid[:15], 0},
		{"extra bytes", 0x8007, seq, append(valid, 0), 0},
		{"failed status", 0x8007, seq, payload(0x1004, 512, 100), 0},
		{"wrong block size", 0x8007, seq, payload(0, 4096, 100), 0},
		{"unknown capacity", 0x8007, seq, payload(0, 512, 0), 0},
		{"invalid SEC_COUNT", 0x8007, seq, payload(0, 512, 1<<32), 0},
	} {
		t.Run(tc.name, func(t *testing.T) {
			reply := encodeMTKFeedFrame(tc.kind, tc.id, tc.data)
			if tc.name == "corrupt checksum" {
				reply[16] ^= 1
			}
			port := &recoveryProbeTestPort{t: t,
				writes:  [][]byte{encodeMTKFeedFrame(0x000b, seq, nil)},
				replies: [][]byte{reply},
			}
			client := &mtkSerialClient{port: port, feedNoReset: true}
			sectors, next, err := client.emmcUserSectors(seq)
			if sectors != tc.want || next != seq+1 || (err != nil) != (tc.want == 0) {
				t.Fatalf("got %d sectors, next %d, err %v", sectors, next, err)
			}
			if tc.name == "legacy" && !strings.Contains(err.Error(), "current J36 loader") {
				t.Fatal(err)
			}
			if len(port.writes) != 0 || err == nil && port.response.Len() != 0 {
				t.Fatal("expected exactly one capacity request and response")
			}
		})
	}
}

// Compile the production handler with a fake EXT_CSD read and no storage write API.
func TestMTKEmmcUserSectorsPayload(t *testing.T) {
	cc, err := exec.LookPath("cc")
	if err != nil {
		t.Skip("native C compiler unavailable")
	}
	data, err := os.ReadFile("../../../MVII/flash/flash_stage.c")
	if err != nil {
		t.Fatal(err)
	}
	source := string(data)
	begin, end := strings.Index(source, "enum {"), strings.Index(source, "typedef int (*usb_data_fn)")
	if begin < 0 || end <= begin {
		t.Fatal("missing production protocol constants")
	}
	program := boardPayloadFixtureHeader + source[begin:end]
	for _, signature := range []string{"static void put_le32(", "static void put_le64(", "static uint32_t get_le32(", "static uint64_t get_le64("} {
		program += boardPayloadFunction(t, source, signature) + "\n"
	}
	program += `
_Static_assert(FRAME_USER_CAPACITY == 0x000b, "capacity command changed");
struct frame { uint16_t type; uint32_t seq, len; };
static uint64_t capacity;
static unsigned queries, answers, errors;
static void mt6592_watchdog_disable(void) {}
static uint64_t mt6592_emmc_user_capacity_sectors(void) { queries++; return capacity; }
static void send_frame(uint16_t type, uint32_t seq, const uint8_t *p, uint32_t n) {
    assert(type == 0x8007 && seq == 17 && n == 16);
    assert(get_le32(p) == (capacity ? FLASH_OK : FLASH_ERR_MSDC));
    assert(get_le32(p+4) == 512 && get_le64(p+8) == capacity);
    answers++;
}
static void send_status(uint16_t type, uint32_t seq, uint32_t status, const char *text) {
    assert(type == FRAME_ERROR && seq == 17 && status == FLASH_ERR_FRAME && text);
    errors++;
}
` + boardPayloadFunction(t, source, "static void handle_user_capacity(") + `
int main(void) {
    struct frame f = {FRAME_USER_CAPACITY, 17, 1};
    handle_user_capacity(&f);
    assert(errors == 1 && !queries && !answers);
    f.len = 0;
    handle_user_capacity(&f);
    capacity = 0x3a4000;
    handle_user_capacity(&f);
    assert(errors == 1 && queries == 2 && answers == 2);
    return 0;
}
`
	dir := t.TempDir()
	path, binary := filepath.Join(dir, "capacity.c"), filepath.Join(dir, "capacity")
	if err := os.WriteFile(path, []byte(program), 0600); err != nil {
		t.Fatal(err)
	}
	if output, err := exec.Command(cc, "-std=c11", "-Wall", "-Wextra", "-Werror", path, "-o", binary).CombinedOutput(); err != nil {
		t.Fatalf("compile capacity handler: %v\n%s", err, output)
	}
	if output, err := exec.Command(binary).CombinedOutput(); err != nil {
		t.Fatalf("capacity fixture: %v\n%s", err, output)
	}
}
