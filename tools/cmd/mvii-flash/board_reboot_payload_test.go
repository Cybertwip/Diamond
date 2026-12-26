package main

import (
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"testing"
)

func boardPayloadFunction(t *testing.T, source, signature string) string {
	t.Helper()
	begin := strings.Index(source, signature)
	if begin < 0 {
		t.Fatal("missing payload function", signature)
	}
	opening := strings.Index(source[begin:], "{")
	if opening < 0 {
		t.Fatal("missing payload body", signature)
	}
	depth := 0
	for i := begin + opening; i < len(source); i++ {
		switch source[i] {
		case '{':
			depth++
		case '}':
			depth--
			if depth == 0 {
				return source[begin : i+1]
			}
		}
	}
	t.Fatal("unterminated payload body", signature)
	return ""
}

// Compile and execute the actual unchanged payload handlers with stubbed I/O.
// This verifies the device-side premise behind host readback-before-FINISH;
// it is separate from the Go protocol mock's host ordering assertions.
func TestBoardMTKPayloadPermitsReadBeforeRebootFinish(t *testing.T) {
	cc, err := exec.LookPath("cc")
	if err != nil {
		t.Skip("native C compiler unavailable for payload-state fixture")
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
	program := boardPayloadFixtureHeader + source[begin:end] + boardPayloadFixtureStubs
	for _, signature := range []string{
		"static int feed_part_is_supported(",
		"static int should_write_boot_status_for_reboot(",
		"static void handle_start(", "static void handle_data(",
		"static void handle_read(", "static void handle_finish(",
	} {
		program += boardPayloadFunction(t, source, signature) + "\n"
	}
	program += boardPayloadFixtureMain
	dir := t.TempDir()
	path, binary := filepath.Join(dir, "payload-state.c"), filepath.Join(dir, "payload-state")
	if err := os.WriteFile(path, []byte(program), 0600); err != nil {
		t.Fatal(err)
	}
	if output, err := exec.Command(cc, "-std=c11", "-Wall", "-Wextra", "-Werror", path, "-o", binary).CombinedOutput(); err != nil {
		t.Fatalf("compile actual payload handlers: %v\n%s", err, output)
	}
	if output, err := exec.Command(binary).CombinedOutput(); err != nil {
		t.Fatalf("payload state fixture: %v\n%s", err, output)
	}
}

const boardPayloadFixtureHeader = `
#include <assert.h>
#include <stdint.h>
#include <string.h>
#include <setjmp.h>
`

const boardPayloadFixtureStubs = `
#define MT6592_EMMC_USER_PART 8u
#define MT6592_EMMC_BOOT1_PART 1u
#define MT6592_EMMC_BOOT2_PART 2u
#define MT6592_MSDC_OK 0
struct frame { uint32_t seq, len; };
static uint8_t g_frame_payload[MAX_FRAME_PAYLOAD + 512u];
static uint64_t g_target_start, g_image_size, g_transfer_len, g_next_stream_offset;
static uint32_t g_emmc_part, g_start_flags, g_started;
static uint8_t storage[512];
static unsigned writes, reads, resets, cleared, done, errors;
static int fail_read;
static jmp_buf reboot;
static uint32_t get_le32(const uint8_t *p) { uint32_t n; memcpy(&n,p,4); return n; }
static uint64_t get_le64(const uint8_t *p) { uint64_t n; memcpy(&n,p,8); return n; }
static void put_le32(uint8_t *p, uint32_t n) { memcpy(p,&n,4); }
static void put_le64(uint8_t *p, uint64_t n) { memcpy(p,&n,8); }
static void mt6592_watchdog_disable(void) {}
static int mt6592_emmc_user_init(void) { return 0; }
static int mt6592_emmc_write_part(uint32_t part, uint64_t off, const uint8_t *data, uint32_t len) {
    assert(part==8 && off==4096 && len==512 && resets==0);
    memcpy(storage,data,len); writes++; return 0;
}
static int mt6592_emmc_read_part(uint32_t part, uint64_t off, uint8_t *data, uint32_t len) {
    assert(part==8 && off==4096 && len==512 && resets==0);
    reads++; if (fail_read) return -1; memcpy(data,storage,len); return 0;
}
static void send_status(uint16_t type, uint32_t seq, uint32_t status, const char *text) {
    (void)seq; (void)text;
    if (type==FRAME_DONE) { assert(status==0); done++; }
    if (type==FRAME_ERROR) { assert(status!=0); errors++; }
}
static void send_frame(uint16_t type, uint32_t seq, const uint8_t *data, uint32_t len) {
    (void)seq; assert(type==FRAME_READ_DATA && len==524);
    assert(get_le64(data)==4096 && get_le32(data+8)==512);
    assert(memcmp(data+12,storage,512)==0);
}
static void send_log(const char *text) { (void)text; }
static void report_msdc_error(uint32_t seq, int code, const char *text) {
    (void)seq; (void)code; (void)text; errors++;
}
static int mt6592_emmc_enable_boot_part(uint32_t part, uint32_t enable) {
    (void)part; (void)enable; assert(0 && "unrequested boot-partition change"); return 0;
}
static int mt6592_bootstatus_publish_flash_pending(void) {
    assert(0 && "unrequested status-sector write"); return 0;
}
static int mt6592_clear_usbdl_flag(void) { assert(resets==0); cleared++; return 1; }
static void mt6592_watchdog_reboot(void) {
    assert(cleared==1 && done==1 && writes==1 && reads==1);
    resets++; longjmp(reboot,1);
}
`

const boardPayloadFixtureMain = `
static void prepare(uint32_t flags) {
    memset(g_frame_payload,0,sizeof(g_frame_payload));
    g_started=0; writes=reads=resets=cleared=done=errors=0; fail_read=0;
    put_le64(g_frame_payload,4096);
    put_le64(g_frame_payload+8,512);
    put_le64(g_frame_payload+16,512);
    put_le32(g_frame_payload+24,8);
    put_le32(g_frame_payload+28,512);
    put_le32(g_frame_payload+32,512);
    put_le32(g_frame_payload+36,flags);
    struct frame f={1,72}; handle_start(&f);
    assert(g_started && g_start_flags==flags && resets==0 && writes==0);
}
static void data(void) {
    put_le64(g_frame_payload,4096); put_le64(g_frame_payload+8,0);
    memset(g_frame_payload+16,0x5a,512);
    struct frame f={2,528}; handle_data(&f);
    assert(g_next_stream_offset==512 && writes==1 && resets==0);
}
static void readback(void) {
    put_le64(g_frame_payload,4096); put_le32(g_frame_payload+8,512);
    put_le32(g_frame_payload+12,8); put_le32(g_frame_payload+16,512);
    struct frame f={3,20}; handle_read(&f);
    assert(g_started && g_target_start==4096 && g_image_size==512);
    assert(g_transfer_len==512 && g_next_stream_offset==512 && g_emmc_part==8);
    assert(writes==1 && reads==1 && resets==0 && done==0);
}
static void finish(void) {
    put_le64(g_frame_payload,512);
    struct frame f={4,40}; handle_finish(&f);
}
int main(void) {
    prepare(FEED_FLAG_REBOOT_AFTER_FLASH); data(); readback();
    assert(g_start_flags==FEED_FLAG_REBOOT_AFTER_FLASH && errors==0);
    if (setjmp(reboot)==0) { finish(); assert(0 && "normal reboot missing"); }
    assert(resets==1 && done==1 && cleared==1);

    prepare(0); data(); readback(); finish();
    assert(g_started==FEED_IDLE && resets==0 && cleared==0 && done==1 && errors==0);

    prepare(FEED_FLAG_REBOOT_AFTER_FLASH); data();
    g_started=FEED_INTERRUPTED; finish();
    assert(errors==1 && resets==0 && cleared==0 && done==0);

    prepare(FEED_FLAG_REBOOT_AFTER_FLASH); finish();
    assert(errors==1 && resets==0 && cleared==0 && done==0);

    prepare(FEED_FLAG_REBOOT_AFTER_FLASH); data(); fail_read=1; readback();
    assert(errors==1 && resets==0 && cleared==0 && done==0);
    return 0;
}
`
