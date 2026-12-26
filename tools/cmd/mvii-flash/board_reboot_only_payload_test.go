package main

import (
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"testing"
)

// Exercise the actual production handlers and dispatch switch with only USB
// responses and volatile reboot controls stubbed. No eMMC/boot-status function
// is defined: adding a storage operation to these handlers fails compilation.
func TestBoardMTKRebootOnlyPayloadGuardsAndDispatch(t *testing.T) {
	cc, err := exec.LookPath("cc")
	if err != nil {
		t.Skip("native C compiler unavailable for payload reboot fixture")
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
	program := boardPayloadFixtureHeader + source[begin:end] + boardRebootOnlyPayloadStubs
	for _, signature := range []string{
		"static void send_hello(",
		"static void handle_reboot(",
		"static void handle_reboot_normal(",
	} {
		program += boardPayloadFunction(t, source, signature) + "\n"
	}
	program += "static void dispatch(struct frame f) {\n" + boardPayloadFunction(t, source, "switch (f.type)") + "\n}\n"
	program += boardRebootOnlyPayloadMain
	dir := t.TempDir()
	path, binary := filepath.Join(dir, "payload-reboot.c"), filepath.Join(dir, "payload-reboot")
	if err := os.WriteFile(path, []byte(program), 0600); err != nil {
		t.Fatal(err)
	}
	if output, err := exec.Command(cc, "-std=c11", "-Wall", "-Wextra", "-Werror", path, "-o", binary).CombinedOutput(); err != nil {
		t.Fatalf("compile actual reboot handlers and dispatch: %v\n%s", err, output)
	}
	if output, err := exec.Command(binary).CombinedOutput(); err != nil {
		t.Fatalf("payload reboot fixture: %v\n%s", err, output)
	}
}

const boardRebootOnlyPayloadStubs = `
_Static_assert(FRAME_REBOOT_NORMAL == 0x000au, "normal reboot command changed");
_Static_assert(FRAME_REBOOT == 0x0006u, "legacy BROM command changed");
_Static_assert(FRAME_REBOOT_NORMAL != FRAME_REBOOT, "normal and BROM commands overlap");
_Static_assert(FEED_CAP_REBOOT_NORMAL == (1u << 17), "normal reboot capability changed");
struct frame { uint16_t type; uint32_t seq, len; };
static uint64_t g_next_stream_offset, g_transfer_len;
static uint32_t g_started;
static uint32_t g_usb_active;
static uint8_t g_usb_token[USB_TOKEN_SIZE];
static int feed_usb_high_speed(void) { return 0; }
static uint32_t expected_sequence, last_status, advertised_caps;
static unsigned clears, brom_sets, resets, done, errors, hellos;
static unsigned events[8], event_count;
static int clear_succeeds;
static jmp_buf reboot;
enum { EVENT_CLEAR=1, EVENT_BROM, EVENT_DONE, EVENT_ERROR, EVENT_WATCHDOG };
static void event(unsigned code) {
    assert(event_count < sizeof(events)/sizeof(events[0]));
    events[event_count++] = code;
}
static uint32_t get_le32(const uint8_t *p) { uint32_t n; memcpy(&n,p,4); return n; }
static void put_le32(uint8_t *p, uint32_t n) { memcpy(p,&n,4); }
static void copy_bytes(uint8_t *to, const uint8_t *from, uint32_t size) { memcpy(to,from,size); }
static void send_frame(uint16_t type, uint32_t seq, const uint8_t *payload, uint32_t len) {
    assert(type==FRAME_HELLO && seq==expected_sequence && len>=12);
    assert(get_le32(payload)==MAX_FEED_CHUNK && get_le32(payload+4)==EMMC_BLOCK_SIZE);
    advertised_caps=get_le32(payload+8); hellos++;
}
static void send_status(uint16_t type, uint32_t seq, uint32_t status, const char *text) {
    (void)text;
    assert(seq==expected_sequence && resets==0);
    last_status=status;
    if (type==FRAME_DONE) {
        assert(status==FLASH_OK && done==0 && errors==0);
        assert(clears+brom_sets==1);
        done++; event(EVENT_DONE);
    } else {
        assert(type==FRAME_ERROR && status!=FLASH_OK && done==0);
        errors++; event(EVENT_ERROR);
    }
}
static void send_log(const char *text) { (void)text; }
static int mt6592_clear_usbdl_flag(void) {
    assert(clears==0 && brom_sets==0 && resets==0 && done==0 && errors==0);
    clears++; event(EVENT_CLEAR); return clear_succeeds;
}
static void mt6592_set_brom_usbdl_flag(void) {
    assert(clears==0 && brom_sets==0 && resets==0 && done==0 && errors==0);
    brom_sets++; event(EVENT_BROM);
}
static void mt6592_watchdog_reboot(void) {
    assert(done==1 && errors==0 && resets==0 && clears+brom_sets==1);
    assert(event_count==2 && events[1]==EVENT_DONE);
    resets++; event(EVENT_WATCHDOG); longjmp(reboot,1);
}
#define FORBIDDEN_HANDLER(name) static void name(const struct frame *f) { (void)f; assert(0 && "unexpected storage or stage1 command"); }
FORBIDDEN_HANDLER(handle_start)
FORBIDDEN_HANDLER(handle_compressed_data)
FORBIDDEN_HANDLER(handle_data)
FORBIDDEN_HANDLER(handle_finish)
FORBIDDEN_HANDLER(handle_read)
FORBIDDEN_HANDLER(handle_user_capacity)
FORBIDDEN_HANDLER(handle_usb_switch)
FORBIDDEN_HANDLER(handle_run_stage1)
`

const boardRebootOnlyPayloadMain = `
static void prepare(void) {
    g_started=0; g_next_stream_offset=0; g_transfer_len=0;
    clears=brom_sets=resets=done=errors=hellos=event_count=0;
    expected_sequence=0x89abcdefu; last_status=advertised_caps=0;
    clear_succeeds=1; memset(events,0,sizeof(events));
}
static void assert_refused(uint32_t status, unsigned expected_clears) {
    assert(last_status==status && errors==1 && done==0 && resets==0 && brom_sets==0);
    assert(clears==expected_clears && event_count==expected_clears+1);
    if (expected_clears) assert(events[0]==EVENT_CLEAR);
    assert(events[event_count-1]==EVENT_ERROR);
}
static void normal_request(uint32_t len) {
    struct frame f={0x000a,expected_sequence,len}; dispatch(f);
}
static void expect_normal_reset(void) {
    const uint32_t was_started=g_started;
    const uint64_t previous_offset=g_next_stream_offset, previous_length=g_transfer_len;
    if (setjmp(reboot)==0) { normal_request(0); assert(0 && "normal reboot missing"); }
    assert(clears==1 && brom_sets==0 && resets==1 && done==1 && errors==0);
    assert(event_count==3 && events[0]==EVENT_CLEAR && events[1]==EVENT_DONE && events[2]==EVENT_WATCHDOG);
    assert(g_started==was_started && g_next_stream_offset==previous_offset && g_transfer_len==previous_length);
}
int main(void) {
    prepare();
    struct frame hello={FRAME_HELLO,expected_sequence,0}; dispatch(hello);
    assert(hellos==1 && (advertised_caps & (1u<<17))!=0 && (advertised_caps & FEED_CAP_LZ4)!=0);
    assert(event_count==0 && clears==0 && brom_sets==0 && resets==0);

    prepare(); normal_request(1); assert_refused(FLASH_ERR_FRAME,0);
    prepare(); normal_request(MAX_FRAME_PAYLOAD); assert_refused(FLASH_ERR_FRAME,0);

    prepare(); g_started=1; g_transfer_len=512; g_next_stream_offset=256;
    normal_request(0); assert_refused(FLASH_ERR_SEQUENCE,0);
    assert(g_started==1 && g_transfer_len==512 && g_next_stream_offset==256);
    prepare(); g_started=1; g_transfer_len=512; g_next_stream_offset=513;
    normal_request(0); assert_refused(FLASH_ERR_SEQUENCE,0);
    prepare(); g_started=FEED_INTERRUPTED; g_transfer_len=g_next_stream_offset=512;
    normal_request(0); assert_refused(FLASH_ERR_SEQUENCE,0);

    prepare(); clear_succeeds=0;
    normal_request(0); assert_refused(FLASH_ERR_BOOT,1);

    prepare(); expect_normal_reset();
    prepare(); g_started=1; g_transfer_len=g_next_stream_offset=512;
    expected_sequence=0xffffffffu; expect_normal_reset();

    /* The established 0x0006 request still explicitly enters BROM. */
    prepare();
    if (setjmp(reboot)==0) {
        struct frame legacy={0x0006,expected_sequence,0}; dispatch(legacy);
        assert(0 && "legacy BROM reboot missing");
    }
    assert(clears==0 && brom_sets==1 && resets==1 && done==1 && errors==0);
    assert(event_count==3 && events[0]==EVENT_BROM && events[1]==EVENT_DONE && events[2]==EVENT_WATCHDOG);
    return 0;
}
`
