"""Exercise Windows cursor selection with named X11 and bitmap Wine cursors."""
from pathlib import Path
import subprocess
import tempfile
import unittest


class WindowsTextInput(unittest.TestCase):
    def test_wine_ibeam_and_non_text_hits(self):
        header = (Path(__file__).resolve().parents[2] / "common/app-keyboard.h").read_text()
        classifier = header[header.index("static inline bool diamond_text_cursor"):header.index("struct diamond_ime {")]
        source = """
#include <assert.h>
#include <stdbool.h>
#include <stdlib.h>
#include <strings.h>
typedef struct {
    unsigned short width, height, xhot, yhot;
    unsigned long *pixels;
    const char *name;
} XFixesCursorImage;
""" + classifier + """
int main(void) {
    unsigned long pixels[32*32]={0};
    XFixesCursorImage image={32,32,16,16,pixels,"xterm"};
    assert(diamond_text_cursor(&image));
    image.name="text";
    assert(diamond_text_cursor(&image));
    image.name="pointer";
    assert(!diamond_text_cursor(&image));
    image.name=NULL;
    assert(!diamond_text_cursor(&image));
    for (int y=7; y<=25; ++y) pixels[y*32+16]=0xff101010UL;
    assert(!diamond_text_cursor(&image));
    for (int x=13; x<=19; ++x)
        pixels[7*32+x]=pixels[25*32+x]=0xff101010UL;
    assert(diamond_text_cursor(&image));
    image.xhot=0;
    assert(!diamond_text_cursor(&image));
    image.xhot=16;
    for (int x=11; x<=21; ++x) pixels[16*32+x]=0xffffffffUL;
    assert(!diamond_text_cursor(&image));
    assert(!diamond_text_cursor(NULL));
    return 0;
}
"""
        with tempfile.TemporaryDirectory() as folder:
            exe = Path(folder) / "cursor"
            subprocess.run(["cc", "-std=c11", "-Wall", "-Wextra", "-Werror", "-x", "c", "-", "-o", exe],
                           text=True, input=source, check=True)
            subprocess.run([exe], check=True, timeout=5)
