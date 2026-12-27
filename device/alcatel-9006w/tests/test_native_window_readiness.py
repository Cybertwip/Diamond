# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Actual mapped Tk windows through the production X11 readiness handler.

No modem, credentials, display hardware, root privilege, or firmware is used.
Requires a Linux host with GCC, X11/XTest development libraries, Tk and Xvfb.
"""
import ctypes.util
import importlib.util
import json
import os
from pathlib import Path
import select
import shutil
import subprocess
import sys
import tempfile
import unittest

BOARD = Path(__file__).resolve().parents[1]


class NativeWindowReadiness(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cc = shutil.which('gcc')
        xtst = ctypes.util.find_library('Xtst')
        damage = ctypes.util.find_library('Xdamage')
        fixes = ctypes.util.find_library('Xfixes')
        if not cc or not xtst or not damage or not fixes or not shutil.which('Xvfb') or not importlib.util.find_spec('tkinter'):
            raise unittest.SkipTest('GCC, Xvfb, Tk, XDamage and XTest are required')
        header = subprocess.run([cc, '-E', '-x', 'c', '-'], input='#include <X11/extensions/XTest.h>\n#include <X11/extensions/Xdamage.h>\n',
                                text=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if header.returncode:
            raise unittest.SkipTest('X11/XTest development headers are required')
        cls.work = tempfile.TemporaryDirectory(prefix='diamond-window-test-')
        cls.addClassCleanup(cls.work.cleanup)
        cls.runner = Path(cls.work.name) / 'window-harness'
        source = Path(cls.work.name) / 'window-harness.c'
        source.write_text('#define main bridge_main\n#include ' + json.dumps(str(BOARD / 'runtime/app-input.c')) + r'''
#undef main
int main(int argc, char **argv) {
    if (argc != 3) return 2;
    struct state state = {.pad = -1, .native_window = !strcmp(argv[1], "native"),
                          .window_ready_path = argv[2], .width = 1024, .height = 522};
    state.display = XOpenDisplay(NULL);
    if (!state.display) return 2;
    XSetErrorHandler(window_error);
    start_window_manager(&state);
    if (!strcmp(argv[1], "modal")) {
        Display *d = state.display;
        Window root = DefaultRootWindow(d);
        Window owner = XCreateSimpleWindow(d, root, 0, 0, 1, 1, 0, 0, 0);
        Window dialog = XCreateSimpleWindow(d, root, 365, 250, 294, 89, 0, 0, 0);
        XClassHint hint = {.res_name="sample", .res_class="Sample.exe"};
        XSetClassHint(d, dialog, &hint);
        XSetTransientForHint(d, dialog, owner);
        XMapWindow(d, owner);
        XSync(d, False);
        window_events(&state);
        if (state.window_ready) return 3;
        XMapWindow(d, dialog);
        XSync(d, False);
        window_events(&state);
        XWindowAttributes a;
        if (!state.window_ready || !XGetWindowAttributes(d, dialog, &a) ||
            a.width != 294 || a.height != 89 || a.x != 365 || a.y != 250) return 4;
        XCloseDisplay(d);
        return 0;
    }
    if (!strcmp(argv[1], "dialog")) {
        Display *d = state.display;
        Window root = DefaultRootWindow(d);
        Window dialog = XCreateSimpleWindow(d, root, 212, 54, 600, 414, 0, 0, 0);
        XClassHint hint = {.res_name="sample", .res_class="Sample.exe"};
        XSetClassHint(d, dialog, &hint);
        XSelectInput(d, dialog, ButtonPressMask | ButtonReleaseMask);
        XMapWindow(d, dialog);
        Window helper = XCreateSimpleWindow(d, root, 0, 0, 1, 1, 0, 0, 0);
        XMapWindow(d, helper);
        XSync(d, False);
        window_events(&state);
        XWindowAttributes a;
        if (!XGetWindowAttributes(d, dialog, &a) || a.x != 212 || a.y != 54 ||
            a.width != 600 || a.height != 414) return 6;
        if (!XGetWindowAttributes(d, helper, &a) || a.width != 1 || a.height != 1) return 7;
        apply_command(&state, &(struct command){.type='M', .a=331, .b=441});
        apply_command(&state, &(struct command){.type='B', .a=1, .b=1});
        apply_command(&state, &(struct command){.type='B', .a=1, .b=0});
        XSync(d, False);
        XEvent click;
        for (int type=ButtonPress; type<=ButtonRelease; ++type)
            if (!XCheckTypedWindowEvent(d, dialog, type, &click) ||
                click.xbutton.x != 119 || click.xbutton.y != 387) return 8;
        XCloseDisplay(d);
        return 0;
    }
    if (!strcmp(argv[1], "damage")) {
        Window root = DefaultRootWindow(state.display);
        if (!state.damage) return 3;
        XSync(state.display, False);
        window_events(&state);
        state.redraw = false;
        for (int i = 0; i < 2; i++) {
            XSync(state.display, False);
            window_events(&state);
            if (state.redraw) return 4;
            XFillRectangle(state.display, root, DefaultGC(state.display, 0), i, i, 8, 8);
            XSync(state.display, False);
            window_events(&state);
            if (!state.redraw) return 5;
            state.redraw = false;
        }
        XCloseDisplay(state.display);
        return 0;
    }
    puts("watching"); fflush(stdout);
    for (int i = 0; i < 300 && !state.window_ready; i++) {
        window_events(&state);
        usleep(10000);
    }
    XCloseDisplay(state.display);
    return state.window_ready ? 0 : 1;
}
''')
        subprocess.run([cc, '-std=c11', '-Wall', '-Wextra', '-Werror', str(source),
                        '-lX11', '-l:' + xtst, '-l:' + damage, '-l:' + fixes, '-o', str(cls.runner)], check=True)

    def check_window(self, body, native=True, expected=True, borderless=False, mode="damage"):
        with tempfile.TemporaryDirectory(dir=self.work.name) as tmp:
            marker = Path(tmp) / 'window-ready'
            read_fd, write_fd = os.pipe()
            try:
                xvfb = subprocess.Popen(['Xvfb', '-displayfd', str(write_fd), '-screen', '0', '1024x522x24',
                                         '-nolisten', 'tcp', '-noreset'], pass_fds=(write_fd,),
                                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            finally:
                os.close(write_fd)
            self.addCleanup(self.stop, xvfb)
            try:
                self.assertTrue(select.select([read_fd], [], [], 5)[0], 'Xvfb startup timeout')
                number = os.read(read_fd, 32).decode().strip()
                self.assertTrue(number.isdigit(), 'Xvfb failed to start')
            finally:
                os.close(read_fd)
            env = dict(os.environ, DISPLAY=':' + number, PYTHONPATH=str(BOARD / 'applications'))
            if body is None:
                subprocess.run([str(self.runner), mode, str(marker)], env=env, timeout=5, check=True)
                return
            bridge = subprocess.Popen([str(self.runner), 'native' if native else 'managed', str(marker)],
                                      env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            try:
                self.assertTrue(select.select([bridge.stdout], [], [], 5)[0])
                self.assertEqual(bridge.stdout.readline().strip(), 'watching')
                # No D-Bus call leaves the fixture: simulate an unavailable broker.
                app = subprocess.Popen([sys.executable, '-c', body], env=env,
                                       stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
                try:
                    _, log = bridge.communicate(timeout=6)
                    if app.poll() is not None:
                        self.fail('App exited before the test completed: ' + app.stderr.read())
                    self.assertEqual(bridge.returncode, 0 if expected else 1, log)
                    self.assertEqual(marker.exists(), expected, log)
                    if expected:
                        self.assertIn(("borderless native" if borderless else "managed") + " window ready", log)
                        self.assertEqual(marker.read_text(), str(bridge.pid) + '\n')
                        self.assertEqual(marker.stat().st_mode & 0o777, 0o600)
                finally:
                    self.stop(app)
                    app.stderr.close()
            finally:
                self.stop(bridge)
                bridge.stdout.close(); bridge.stderr.close()
                self.stop(xvfb)

    def test_damage_notifies_only_on_changes_and_rearms(self):
        self.check_window(None)

    def test_wine_dialog_keeps_geometry_and_receives_the_visible_tap(self):
        self.check_window(None, mode="dialog")

    def test_short_wine_modal_is_a_first_window(self):
        self.check_window(None, mode="modal")

    @staticmethod
    def stop(process):
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                process.kill(); process.wait(timeout=2)

    def test_all_native_apps_report_ready_even_without_broker(self):
        for module, name in [('phone', 'Phone'), ('alice', 'Alice'), ('network', 'Network')]:
            with self.subTest(app=name):
                self.check_window('from touchui import Client\n'
                                  'def unavailable(*a, **k): raise RuntimeError("fixture offline")\n'
                                  'Client.request = unavailable\n'
                                  f'from {module} import {name}\n{name}().run()', borderless=True)

    def test_small_native_popup_does_not_report_ready(self):
        self.check_window('import tkinter as tk\nr=tk.Tk();r.overrideredirect(True);'
                          'r.geometry("240x120+0+0");r.mainloop()', expected=False)

    def test_external_override_redirect_does_not_report_ready(self):
        self.check_window('import tkinter as tk\nr=tk.Tk();r.overrideredirect(True);'
                          'r.geometry("1024x522+0+0");r.mainloop()', native=False, expected=False)

    def test_managed_window_still_reports_ready(self):
        self.check_window('import tkinter as tk\nr=tk.Tk();r.geometry("800x400+10+10");r.mainloop()',
                          native=False)


if __name__ == '__main__':
    unittest.main()
