# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Exercise the J13 render loop with real threads and simulated GPU and fbdev."""
from pathlib import Path
import select
import shutil
import struct
import subprocess
import tempfile
import unittest

RUNTIME = Path(__file__).resolve().parents[1] / "device/joinet-j13/runtime"

# Use host libc declarations in place of the ARM32 imports. The CI input
# test compiles the unmodified worker against the board's Bionic and GLES.
HOST = r"""
#include <assert.h>
#include <fcntl.h>
#include <pthread.h>
#include <stdatomic.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/socket.h>
#include <unistd.h>
#define _Static_assert(...)
#define fdprintf dprintf
static int test_ioctl(int, unsigned, void *);
#define ioctl test_ioctl
"""

DISPLAY = r"""
static uint32_t pages[3][HEIGHT][WIDTH], images[SCISSOR][HEIGHT][WIDTH+8];
static atomic_uint drawn;
static unsigned shown, bound;
static int overlap, lock_failure, pan_failure;
static int app_mode, app_draw;
static unsigned tex_width, tex_height, tex_rows[HEIGHT];

// Mark the center, side and top of every target. Padded source rows
// and alternating crops exercise the real row, pitch and offset handling.
void glBindFramebuffer(GLenum type, GLuint id) { bound = id ? id-1 : FULL; }
void glFinish(void) {
    struct native_buffer *b = &buffers[bound];
    images[bound][0][0] = atomic_load(&drawn)+1;
    images[bound][b->height/2][0] = atomic_load(&drawn)+1;
    images[bound][b->height/2][b->width/2] = atomic_load(&drawn)+1;
    atomic_fetch_add(&drawn,1);
}
void glReadPixels(GLint x, GLint y, GLsizei w, GLsizei h, GLenum fmt, GLenum type, void *p) {
    ((uint32_t *)p)[0] = atomic_load(&drawn)+1;
    ((uint32_t *)p)[w*(h/2)] = atomic_load(&drawn)+1;
    ((uint32_t *)p)[w*(h/2)+w/2] = atomic_fetch_add(&drawn,1)+1;
}
GLenum glGetError(void) {return GL_NO_ERROR;}
void glScissor(GLint x, GLint y, GLsizei w, GLsizei h) {}
void glViewport(GLint x, GLint y, GLsizei w, GLsizei h) {}
void glEnable(GLenum t) {}
void glDisable(GLenum t) {}
void glClear(GLbitfield t) {}
void glBufferData(GLenum t, ptrdiff_t n, const void *p, GLenum usage) {
    app_draw = ((const float *)p)[7] == 4.f;
}
void glUseProgram(GLuint program) {}
void glDrawArrays(GLenum t, GLint start, GLsizei count) {
    if (app_draw) {
        assert(tex_height);
        dprintf(2,"sample %u %u %u\n",tex_rows[0],tex_rows[1],tex_rows[tex_height-1]);
    }
}
void glTexImage2D(GLenum t, GLint i, GLint f, GLsizei w, GLsizei h, GLint b,
                  GLenum fmt, GLenum type, const void *p) {
    assert(w>0 && w<=WIDTH && h>0 && h<=HEIGHT);
    tex_width=w; tex_height=h;
    for (int j=0;j<h;j++) tex_rows[j]=((const uint8_t *)p)[j*w*4];
    dprintf(2,"allocate %d %d\n",w,h);
}
void glTexSubImage2D(GLenum t, GLint l, GLint x, GLint y, GLsizei w, GLsizei h,
                     GLenum fmt, GLenum type, const void *p) {
    assert(x==0 && y>=0 && w==tex_width && h>0 && y+h<=tex_height);
    for (int j=0;j<h;j++) tex_rows[y+j]=((const uint8_t *)p)[j*w*4];
    dprintf(2,"update %d %d\n",y,h);
}

static int lock(const struct gralloc_module *m, buffer_handle image, int use, int x, int y,
                int w, int h, void **p) {
    if (lock_failure && shown == 2) return -1;
    // Prove the next GPU pass can finish before this CPU copy begins.
    // Reusing the same buffer here would overwrite the serial number.
    if (overlap && shown == 0) while (atomic_load(&drawn) < 2) usleep(100);
    *p = (void *)image;
    return 0;
}
static int unlock(const struct gralloc_module *m, buffer_handle image) {return 0;}
static const struct gralloc_module driver = {.lock=lock,.unlock=unlock};

static int test_ioctl(int fd, unsigned op, void *arg) {
    unsigned page = ((struct fb_var_screeninfo *)arg)->yoffset / HEIGHT;
    assert(op == FBIOPAN_DISPLAY && page < 3);
    if (flipping && page == 0) return 0; // Restore the original page on exit.
    static unsigned top[3], side[3];
    if (pan_failure && flipping && shown == 3) {
        top[0]=top[page];
        side[0]=side[page];
        return -1;
    }
    assert(page == (flipping ? 1 + shown%2 : 0));
    // Each 20-packet cycle contains two full frames, eight strips,
    // eight tiles and a final strip/tile pair. Check untouched regions
    // independently on both pages, including gralloc and GL fallbacks.
    unsigned phase = shown%20;
    ++shown;
    if (app_mode || phase < 2) top[page] = shown;
    if (app_mode || phase < 10 || phase == 18) side[page] = shown;
    assert(pages[page][0][0] == top[page]);
    assert(pages[page][HEIGHT/2][0] == side[page]);
    assert(pages[page][HEIGHT/2][WIDTH/2] == shown);
    return 0;
}

int main(int argc, char **argv) {
    const char *mode = argv[1];
    app_mode = !strcmp(mode,"app");
    overlap = !strcmp(mode,"overlap");
    lock_failure = !strcmp(mode,"lock-failure");
    pan_failure = !strcmp(mode,"pan-failure");
    if (strcmp(mode,"pbuffer")) {
        gralloc = &driver;
        for (int i=0; i<SCISSOR; ++i) {
            int tile = i == TILE || i == TILE_ALT;
            int strip = i == STRIP || i == STRIP_ALT;
            if ((i != FULL && !strcmp(mode,"main-only")) || (i%2 && !strcmp(mode,"single"))
                || (tile && !strcmp(mode,"no-tile"))
                || (strip && !strcmp(mode,"no-strip"))) continue;
            fbos[i] = i+1;
            buffers[i].handle = images[i];
            buffers[i].stride = WIDTH+8;
            buffers[i].width = tile ? RIGHT-LEFT : WIDTH;
            buffers[i].height = tile ? BOTTOM-TOP : strip ? STRIP_HEIGHT : HEIGHT;
        }
    }
    mapping = (uint8_t *)pages;
    fix.line_length = WIDTH*4;
    flipping = strcmp(mode,"single-page") != 0;
    back_y = flipping ? HEIGHT : 0;
    int status = run_frames();
    assert(threaded == (gralloc != NULL && strcmp(mode,"single-page") != 0));
    return status;
}
"""


@unittest.skipUnless(shutil.which("cc"), "Host C compiler required")
class J13Scanout(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.worker = Path(tmp.name) / "scanout"
        code = (RUNTIME / "pvr-render.c").read_text()
        code = code[:code.index("extern int read(")] + code[code.index("enum { WIDTH"):]
        code = code.replace("static long display_thread;", "static pthread_t display_thread;")
        code = code[:code.index("int main(")] + "static int run_frames(void) {\n" + code[code.index("    start_scanout();"):]
        subprocess.run(["cc", "-O2", "-std=gnu11", "-pthread", "-I", RUNTIME, "-x", "c",
                        "-", "-o", cls.worker], input=HOST + code + DISPLAY, text=True, check=True)

    @staticmethod
    def packet(flags=0):
        return struct.pack("<I120x", flags | 3)

    @staticmethod
    def application(a, b, payload=b"", partial=False):
        vertex = struct.pack("<10f", 0, 0, 0, 1, 1, 1, 1, 4, 0, 1)
        header = 0x90000003 if partial else 0x80000003
        return struct.pack("<I", header) + vertex * 3 + struct.pack("<II", a, b) + payload

    def test_app_reuses_storage_and_updates_only_the_requested_rows(self):
        frame = self.application
        packets = [frame(2, 3, bytes([11])*8 + bytes([22])*8 + bytes([33])*8),
                   frame(1, 1, bytes([77])*8, True), frame(0, 0, partial=True),
                   frame(2, 3, bytes([99])*24), self.packet(),
                   frame(2, 3, bytes([66])*24), frame(1, 2, bytes([44])*4 + bytes([55])*4)]
        result = subprocess.run([self.worker, "app"], input=b"".join(packets) + bytes(4),
                                capture_output=True, timeout=5)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, bytes([1]) * len(packets))
        log = [line for line in result.stderr.decode().splitlines() if not line.startswith("SGX ")]
        self.assertEqual(log, ["allocate 2 3", "sample 11 22 33", "update 1 1", "sample 11 77 33",
                               "sample 11 77 33", "update 0 3", "sample 99 99 99",
                               "update 0 3", "sample 66 66 66", "allocate 1 2", "sample 44 55 55"])

    def test_invalid_or_stale_app_updates_are_rejected(self):
        full = self.application(2, 3, bytes(24))
        keep = self.application(0, 0, partial=True)
        for label, data in [
            ("missing", keep), ("expired", full + self.packet() + keep),
            ("overrun", full + self.application(2, 2, bytes(16), True)),
            ("empty offset", full + self.application(1, 0, partial=True)),
            ("truncated", full + self.application(0, 2, bytes(15), True)),
            ("excess width", self.application(1025, 1, bytes(4100))),
            ("flag alone", self.packet(1 << 28)),
            ("stale sample", full + struct.pack("<I", 3) + full[4:124]),
        ]:
            with self.subTest(label=label):
                result = subprocess.run([self.worker, "app"], input=data, capture_output=True, timeout=5)
                self.assertEqual(result.returncode, 1, result.stderr)

    def test_alternating_pages_and_fallbacks(self):
        packets = [self.packet(flag) for flag in
                   ([0, 0] + [1 << 29] * 8 + [1 << 30] * 8 + [1 << 29, 1 << 30]) * 8]
        for mode in ("overlap", "single", "no-tile", "no-strip", "main-only",
                     "pbuffer", "single-page", "pan-failure"):
            with self.subTest(mode=mode):
                result = subprocess.run([self.worker, mode], input=b"".join(packets) + bytes(4),
                                        capture_output=True, timeout=8)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout, bytes([1]) * len(packets))

    def test_static_frame_and_failed_copy_wake_dashboard_without_next_packet(self):
        with subprocess.Popen([self.worker, "lock-failure"], stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, bufsize=0) as worker:
            try:
                for expected in (1, 1, 0):
                    worker.stdin.write(self.packet())
                    self.assertTrue(select.select([worker.stdout], [], [], 3)[0])
                    self.assertEqual(worker.stdout.read(1), bytes([expected]))
                worker.stdin.close()
                self.assertEqual(worker.wait(timeout=3), 1)
            finally:
                if worker.poll() is None:
                    worker.kill()
