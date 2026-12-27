"""Exercise the foreground X11 wait with a queued event and real sockets."""

from pathlib import Path
import subprocess
import tempfile
import unittest
import sys


class GameDisplay(unittest.TestCase):
    def test_plain_guest_frames_respect_both_strides_and_composition(self):
        source = (Path(__file__).resolve().parents[1] / "tools/app-runner.c").read_text()
        start = source.index("static bool direct_guest_frame(")
        end = source.index("static void draw_cursor(", start)
        test = r"""
#include <assert.h>
#include <stdbool.h>
#include <string.h>
#include <sys/types.h>
struct fb_var_screeninfo { unsigned xres, yres, xoffset, yoffset; };
struct fb_fix_screeninfo { unsigned line_length; };
static bool write_pixels(int fd, const char *data, size_t size, off_t offset) {
    (void)fd; (void)data; (void)size; (void)offset;
    assert(0 && "direct presentation must never block on a file write");
    return false;
}
""" + source[start:end] + r"""
int main(void) {
    char out[64] = {0}, expected[64] = {0};
    const char src[] = "abcdefghPAD1ijklmnopPAD2";
    struct fb_var_screeninfo var = {2,2,1,1};
    struct fb_fix_screeninfo fix = {16};
    assert(direct_guest_frame(true,false,out,src,false,false));
    assert(!direct_guest_frame(false,false,out,src,false,false));
    assert(!direct_guest_frame(true,true,out,src,false,false));
    assert(!direct_guest_frame(true,false,NULL,src,false,false));
    assert(!direct_guest_frame(true,false,out,NULL,false,false));
    assert(!direct_guest_frame(true,false,out,src,true,false));
    assert(!direct_guest_frame(true,false,out,src,false,true));
    memcpy(expected+20, "abcdefgh", 8);
    memcpy(expected+36, "ijklmnop", 8);
    assert(present_frame(-1,out,src,12,&var,&fix));
    assert(!memcmp(out,expected,sizeof out));
    var.xoffset=var.yoffset=0;
    fix.line_length=8;
    assert(present_frame(-1,out,"abcdefghijklmnop",8,&var,&fix));
    assert(!memcmp(out,"abcdefghijklmnop",16));
}
"""
        with tempfile.TemporaryDirectory() as directory:
            exe = Path(directory) / "presentation"
            subprocess.run(["cc", "-std=gnu11", "-Wall", "-Wextra", "-Werror",
                            "-x", "c", "-", "-o", exe], input=test, text=True, check=True)
            subprocess.run([exe], check=True, timeout=5)

    def test_windows_extraction_and_progress_dialog_handoff(self):
        source = (Path(__file__).resolve().parents[1] / "tools/app-runner.c").read_text()
        start = source.index("static bool windows_surface(")
        end = source.index("static bool fit_browser_window(", start)
        test = r"""
#include <assert.h>
#include <stdint.h>
#include <stdbool.h>
#include <stddef.h>
enum { InputOutput=1, IsViewable=2 };
typedef int Display;
typedef unsigned long Window;
typedef struct { int map_state, class, width, height, x, y; } XWindowAttributes;
static const int browser_width = 640, browser_height = 480;
static Window windows[] = {0, 1, 2};
static XWindowAttributes attrs[] = {
    {IsViewable, InputOutput, 1, 1, 0, 0},
    {IsViewable, InputOutput, 320, 40, 20, 20},
    {IsViewable, InputOutput, 480, 320, 640, 0}
};
static int XQueryTree(Display *d, Window root, Window *r, Window *p, Window **w, unsigned *n) {
    (void)d; (void)root; *r=0; *p=0; *w=windows; *n=3; return 1;
}
static int XGetWindowAttributes(Display *d, Window w, XWindowAttributes *a) {
    (void)d; *a=attrs[w]; return 1;
}
static void XFree(Window *w) { assert(w==windows); }
""" + source[start:end] + r"""
int main(void) {
    uint64_t gap=0;
    assert(windows_window_visible(NULL, 0));
    attrs[1].map_state=0;
    assert(!windows_window_visible(NULL, 0));
    // No visible window for longer than the original startup deadline.
    assert(!windows_session_finished(true, false, 100, &gap));
    assert(!windows_session_finished(true, false, 200000, &gap));
    // Bootstrapper exits, its child maps a small progress dialog.
    assert(!windows_session_finished(false, false, 200001, &gap));
    attrs[1].map_state=IsViewable;
    assert(!windows_session_finished(false, windows_window_visible(NULL,0), 202000, &gap));
    assert(!windows_session_finished(false, true, 400000, &gap));
    assert(!windows_session_finished(false, false, 400010, &gap));
    assert(windows_session_finished(false, false, 403010, &gap));
}
"""
        with tempfile.TemporaryDirectory() as directory:
            exe = Path(directory) / "handoff"
            subprocess.run(["cc", "-std=gnu11", "-Wall", "-Wextra", "-Werror",
                            "-x", "c", "-", "-o", exe], input=test, text=True, check=True)
            subprocess.run([exe], check=True, timeout=5)

    @unittest.skipUnless(sys.platform.startswith("linux"), "Linux evdev directory notifications")
    def test_discovery_tracks_hotplug_without_probing_unchanged_devices(self):
        source = (Path(__file__).resolve().parents[1] / "tools/app-runner.c").read_text()
        start = source.index("static int watch_inputs(")
        end = source.index("\n}", source.index("static bool inputs_changed(")) + 2
        test = r"""
#include <assert.h>
#include <errno.h>
#include <fcntl.h>
#include <stdbool.h>
#include <stdio.h>
#include <sys/inotify.h>
#include <sys/stat.h>
#include <unistd.h>
""" + source[start:end] + r"""
int main(void) {
    assert(mkdir("input", 0700) == 0);
    int watch = watch_inputs("input");
    assert(watch >= 0 && (fcntl(watch, F_GETFD) & FD_CLOEXEC));
    assert(!inputs_changed(&watch));
    int fd = open("input/event0", O_RDWR | O_CREAT, 0600);
    assert(fd >= 0 && inputs_changed(&watch));
    // Input activity and ordinary open/close must never schedule a full probe.
    assert(write(fd,"x",1) == 1);
    close(fd);
    for (int i=0; i<1000; ++i) assert(!inputs_changed(&watch));
    assert(chmod("input/event0", 0640) == 0 && inputs_changed(&watch));
    assert(rename("input/event0", "input/event2") == 0 && inputs_changed(&watch));
    assert(unlink("input/event2") == 0 && inputs_changed(&watch));
    assert(!inputs_changed(&watch));
    assert(rmdir("input") == 0 && inputs_changed(&watch));
    assert(watch == -1 && inputs_changed(&watch));
    assert(watch_inputs("missing") == -1);
    return 0;
}
"""
        with tempfile.TemporaryDirectory() as directory:
            exe = Path(directory) / "input"
            subprocess.run(["cc", "-std=gnu11", "-Wall", "-Wextra", "-Werror",
                            "-x", "c", "-", "-o", exe], input=test, text=True, check=True)
            with tempfile.TemporaryDirectory() as root:
                subprocess.run([exe], cwd=root, check=True, timeout=5)

    def test_frame_intervals(self):
        runner = Path(__file__).resolve().parents[1] / "tools/app-runner.c"
        source = runner.read_text()
        start = source.index("struct frame_timing {")
        end = source.index("\n}", source.index("static void record_frame(")) + 2
        test = r"""
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <time.h>
""" + source[start:end] + r"""
int main(void) {
    struct frame_timing t = {0};
    struct timespec first = {.tv_sec = 14000, .tv_nsec = 12345000};
    uint64_t origin = timestamp_us(&first);
    assert(origin == 14000012345ULL);
    record_frame(&t, origin - 500, origin);
    for (uint64_t i = 1; i <= 157; ++i)
        record_frame(&t, origin + 50000*i - 600, origin + 50000*i);
    assert(t.intervals == 157 && !t.over50 && !t.over100);
    record_frame(&t, origin + 7999000, origin + 8000000);
    assert(!t.intervals && t.previous == origin + 8000000);
    record_frame(&t, origin + 8029900, origin + 8030000);
    assert(t.intervals == 1 && t.longest == 30000 && t.copy_max == 100);
    return 0;
}
"""
        with tempfile.TemporaryDirectory() as directory:
            exe = Path(directory) / "timing"
            subprocess.run(["cc", "-std=gnu11", "-Wall", "-Wextra", "-Werror",
                            "-x", "c", "-", "-o", exe], input=test, text=True, check=True)
            run = subprocess.run([exe], check=True, capture_output=True, text=True)
            self.assertIn("158 intervals/8000 ms max_us=150000 copy_max_us=1000 over50=1 over100=1", run.stderr)

    def test_damage_wait(self):
        runner = Path(__file__).resolve().parents[1] / "tools/app-runner.c"
        source = runner.read_text()
        start = source.index("static void wait_for_game_damage(")
        end = source.index("\n}", start) + 2
        test = r"""
#include <assert.h>
#include <errno.h>
#include <poll.h>
#include <sys/socket.h>
#include <unistd.h>
typedef struct { int fd, queued; } Display;
struct InputDevice { int fd; };
#define XPending(d) ((d)->queued)
#define ConnectionNumber(d) ((d)->fd)
static int calls, ready;
static int checked_poll(struct pollfd *fds, nfds_t count, int ms) {
    assert(ms == 8 && (count == 2 || count == 3));
    assert(fds[0].events == POLLIN && fds[1].events == POLLIN);
    ++calls;
    ready = poll(fds, count, ms);
    return ready;
}
#define poll checked_poll
""" + source[start:end] + r"""
int main(void) {
    int x[2], control[2];
    assert(socketpair(AF_UNIX, SOCK_STREAM, 0, x) == 0);
    assert(socketpair(AF_UNIX, SOCK_STREAM, 0, control) == 0);
    assert(dup2(control[0], STDIN_FILENO) == STDIN_FILENO);
    close(control[0]);
    Display display = {x[0], 1};
    wait_for_game_damage(&display, NULL, 0);
    assert(!calls);
    display.queued = 0;
    wait_for_game_damage(&display, NULL, 0);
    assert(calls == 1 && ready == 0);
    int writers[] = {x[1], control[1]};
    int readers[] = {x[0], STDIN_FILENO};
    for (int i = 0; i < 2; ++i) {
        char ch = 0;
        assert(write(writers[i], "x", 1) == 1);
        wait_for_game_damage(&display, NULL, 0);
        assert(calls == i + 2 && ready == 1);
        assert(read(readers[i], &ch, 1) == 1 && ch == 'x');
    }
    int pad[2];
    assert(pipe(pad) == 0);
    struct InputDevice input = {pad[0]};
    assert(write(pad[1],"A",1) == 1);
    wait_for_game_damage(&display, &input, 1);
    assert(calls == 4 && ready == 1);
    char held;
    assert(read(pad[0], &held, 1) == 1 && held == 'A');
    close(pad[0]);
    close(pad[1]);
    close(control[1]);
    wait_for_game_damage(&display, NULL, 0);
    assert(calls == 5 && ready == 1);
    close(x[0]);
    close(x[1]);
    return 0;
}
"""
        with tempfile.TemporaryDirectory() as directory:
            exe = Path(directory) / "check"
            subprocess.run(["cc", "-std=gnu11", "-Wall", "-Wextra", "-Werror",
                            "-x", "c", "-", "-o", exe], input=test, text=True, check=True)
            subprocess.run([exe], check=True, timeout=5)


if __name__ == "__main__":
    unittest.main()
