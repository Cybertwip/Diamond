"""Check the J36 runner's graphics selection with real package descriptors."""

import os
from pathlib import Path
import subprocess
import tempfile
import unittest


class GamePackage(unittest.TestCase):
    def test_library_and_deployed_games_use_the_same_validated_marker(self):
        tools = Path(__file__).resolve().parents[1] / "tools"
        source = (tools / "app-runner.c").read_text()
        start = source.index("static bool native_gles_package(")
        end = source.index("\n}", start) + 2
        selection = source.index("// GLES2 exports open")
        finish = source.index("if (library_game) {", selection)
        test = r"""
#include <assert.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include "debug-app.h"
""" + source[start:end] + r"""
static bool fallback;
static void configure_app_gl(void) { fallback = true; }
static void check(int package, const char *executable, bool library_game, bool native) {
    const char *render_node = "/dev/dri/renderD128";
    (void)library_game;
    unsetenv("DIAMOND_RENDER_NODE");
    setenv("LIBGL_ALWAYS_SOFTWARE", "1", 1);
    fallback = false;
""" + source[selection:finish] + r"""
    assert(fallback == !native);
    assert((getenv("LIBGL_ALWAYS_SOFTWARE") == NULL) == native);
    const char *node = getenv("DIAMOND_RENDER_NODE");
    assert(native ? node && !strcmp(node, render_node) : node == NULL);
}
int main(int argc, char **argv) {
    assert(argc == 3 && app_name("game"));
    int package = open(argv[1], O_RDONLY | O_DIRECTORY);
    assert(package >= 0 && debug_package_kind(package) == DEBUG_APP_LINUX);
    char entry[1024];
    int program = installed_executable(package, entry, sizeof entry);
    assert(program >= 0);
    close(program);
    bool native = atoi(argv[2]);
    check(package, entry, false, native);
    check(package, entry, true, native);
    check(package, "", false, false);
    close(package);
    return 0;
}
"""
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            exe = base / "check"
            subprocess.run(["cc", "-std=gnu11", "-Wall", "-Wextra", "-Werror",
                            "-I", tools, "-x", "c", "-", "-o", exe],
                           input=test, text=True, check=True)
            package = base / "game"
            export = package / "axslc"
            export.mkdir(parents=True)
            (package / ".mixdbg-entry").write_text("run")
            (package / "run").touch()
            marker = export / "diamond-gles2"

            def check(valid=False):
                subprocess.run([exe, package, str(int(valid))], check=True, timeout=5)

            check()
            for value in (b"", b"1", b"2\n", b"1\nextra", b"1\n"):
                with self.subTest(value=value):
                    marker.write_bytes(value)
                    check(value == b"1\n")
            outside = base / "outside"
            marker.rename(outside)
            marker.symlink_to(outside)
            check()
            marker.unlink()
            os.mkfifo(marker)
            check()
            marker.unlink()
            export.rmdir()
            outside.rename(base / marker.name)
            export.symlink_to(base)
            check()


if __name__ == "__main__":
    unittest.main()
