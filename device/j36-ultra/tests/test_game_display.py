"""Exercise the foreground X11 wait with a queued event and real sockets."""

from pathlib import Path
import subprocess
import tempfile
import unittest
import sys


class GameDisplay(unittest.TestCase):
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
#define XPending(d) ((d)->queued)
#define ConnectionNumber(d) ((d)->fd)
static int calls, ready;
static int checked_poll(struct pollfd *fds, nfds_t count, int ms) {
    assert(ms == 8 && count == 2);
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
    wait_for_game_damage(&display);
    assert(!calls);
    display.queued = 0;
    wait_for_game_damage(&display);
    assert(calls == 1 && ready == 0);
    int writers[] = {x[1], control[1]};
    int readers[] = {x[0], STDIN_FILENO};
    for (int i = 0; i < 2; ++i) {
        char ch = 0;
        assert(write(writers[i], "x", 1) == 1);
        wait_for_game_damage(&display);
        assert(calls == i + 2 && ready == 1);
        assert(read(readers[i], &ch, 1) == 1 && ch == 'x');
    }
    close(control[1]);
    wait_for_game_damage(&display);
    assert(calls == 4 && ready == 1);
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
