"""Camera regressions. Set DISPLAY (e.g. Xvfb) for the Tk + FFmpeg smoke."""
import importlib.util
import os
import selectors
import signal
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import tkinter as tk
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "device/common/diamond-camera.py"
spec = importlib.util.spec_from_file_location("diamond_camera", APP)
camera = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = camera
spec.loader.exec_module(camera)


def test_mount_open(path):
    return os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)


class SourcePolicyTests(unittest.TestCase):
    def test_network_accepts_only_explicit_video_protocols_without_credentials(self):
        for url in ("rtsp://192.168.0.7/camera", "https://cam.example/video",
                    "http://[fd00::1]:8080/?action=stream"):
            source = camera.network_source(url)
            self.assertEqual(source.address, url)
            self.assertNotIn(url, source.label + source.detail)
            argv = camera.ffmpeg_command("/usr/bin/ffmpeg", source, 320, 180)
            self.assertEqual(argv[argv.index("-i") + 1], url)
            self.assertNotIn("file", argv[argv.index("-protocol_whitelist") + 1])
        for url in ("file:///etc/passwd", "http://", "rtsp://admin:123@host/view",
                    "https://cam/?token=private", "https://cam/path\ninput", "https://cam:99999/view",
                    "https://cam/#private", "http://cam:0/stream"):
            with self.subTest(url=url), self.assertRaises(ValueError) as error:
                camera.network_source(url)
            self.assertNotIn(url, str(error.exception))

    def test_lens_cycle_prefers_builtins_and_excludes_in_use_nodes(self):
        rear = camera.Source("local", "/dev/video0", "Main", channel=0)
        front = camera.Source("local", "/dev/video0", "Front", channel=1)
        usb = camera.Source("local", "/dev/video3", "External", usb=True)
        devices = [rear, front, usb]
        self.assertEqual(camera.next_lens(devices, rear, set()), front)
        self.assertEqual(camera.next_lens(devices, front, set()), rear)
        self.assertIsNone(camera.next_lens(devices, usb, {rear.address}))
        self.assertIsNone(camera.next_lens([rear], rear, set()))
        argv = camera.ffmpeg_command("ffmpeg", front, 320, 200)
        self.assertEqual(argv[argv.index("-channel")+1], "1")

    def test_local_device_probe_skips_non_devices_and_symlinks(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)
            (path / "video0").write_text("not a camera")
            (path / "video1").symlink_to("/dev/null")
            self.assertEqual(camera.capture_devices(path), [])
        with self.assertRaises(ValueError):
            camera.ffmpeg_command("/usr/bin/ffmpeg", camera.Source("local", "/tmp/video0", "Fake"), 320, 180)

    def test_output_uses_only_the_supervisor_mount(self):
        with patch.dict(os.environ, {"DIAMOND_CAMERA_OUTPUT": "/tmp"}):
            self.assertIsNone(camera.configured_output())
        with patch.dict(os.environ, {"DIAMOND_CAMERA_OUTPUT": str(camera.SD_OUTPUT)}), \
                patch.object(Path, "is_mount", return_value=False):
            self.assertIsNone(camera.configured_output())

    def test_snapshots_are_png_and_do_not_create_missing_base_directory(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(camera, "open_sd_output", test_mount_open):
            root = Path(temp)
            with self.assertRaises(OSError):
                camera.snapshot_rgb(root / "missing", 1, 1, b"\xff\x00\x00")
            self.assertFalse((root / "missing").exists())
            target = camera.snapshot_rgb(root, 1, 1, b"\xff\x00\x00")
            self.assertTrue(target.read_bytes().startswith(b"\x89PNG\r\n\x1a\n"))
            self.assertTrue(target.name.endswith(".png"))
            self.assertFalse(list(root.glob(".diamond-camera-*")))
    def test_save_refuses_unmounted_fallback_at_the_exact_sd_path(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "diamond-camera"
            path.mkdir()
            with patch.object(camera, "SD_OUTPUT", path), patch.dict(os.environ, {"DIAMOND_CAMERA_OUTPUT": str(path)}):
                with self.assertRaisesRegex(OSError, "not mounted"):
                    camera.snapshot_rgb(path, 1, 1, b"\xff\x00\x00")
            self.assertFalse(list(path.iterdir()))

    def test_snapshot_never_reopens_the_destination_after_pinning_it(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "camera"
            path.mkdir()
            detached = path.with_name("old-mount")

            def open_before_detach(directory):
                fd = test_mount_open(directory)
                directory.rename(detached)
                directory.mkdir()
                return fd

            with patch.object(camera, "open_sd_output", open_before_detach):
                result = camera.snapshot_rgb(path, 1, 1, b"\xff\x00\x00")
            self.assertFalse(list(path.iterdir()))
            self.assertTrue((detached / result.name).read_bytes().startswith(b"\x89PNG"))


CHILD_TEST = r"""
import importlib.util
from pathlib import Path
import shutil
import sys
import time
app_file, mode = sys.argv[1:3]
spec = importlib.util.spec_from_file_location("camera_lifetime_fixture", app_file)
mod = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = mod
spec.loader.exec_module(mod)
ffmpeg = shutil.which("ffmpeg")
def command():
    return [ffmpeg, "-nostdin", "-loglevel", "error", "-re", "-f", "lavfi", "-i",
            "color=blue:s=64x64:r=10", "-threads", "1", "-c:v", "rawvideo",
            "-pix_fmt", "rgb24", "-f", "rawvideo", "pipe:1"]
previews = [mod.Preview(command(), 64, 64) for _ in range(2)]
deadline = time.monotonic() + 5
while not all(p.newest is not None for p in previews) and time.monotonic() < deadline:
    time.sleep(.03)
assert all(p.newest is not None and p.process.poll() is None for p in previews)
print(" ".join(str(p.process.pid) for p in previews), flush=True)
if mode == "term":
    import tkinter as tk
    root = tk.Tk()
    app = mod.Camera(root, discover=lambda: [])
    for preview, feed in zip(previews, app.feeds):
        feed.preview = preview
        feed.source = mod.Source("local", "/dev/video0", "Test")
    mod.install_shutdown_hooks(root, app.close)
    print("READY", flush=True)
    root.mainloop()
    print("CLOSED", flush=True)
else:
    time.sleep(25)
"""


@unittest.skipUnless(sys.platform.startswith("linux") and shutil.which("ffmpeg"), "needs Linux and FFmpeg")
class DecoderLifetime(unittest.TestCase):
    def test_wrong_parent_is_rejected_before_exec(self):
        result = subprocess.run([sys.executable, str(APP), camera.DECODER_WRAPPER,
                                 str(os.getpid() + 100000), shutil.which("ffmpeg"), "-version"],
                                capture_output=True, timeout=6)
        self.assertEqual(result.returncode, 125)
        self.assertEqual(result.stdout, b"")

    def run_lifetime(self, mode):
        with subprocess.Popen([sys.executable, "-B", "-u", "-c", CHILD_TEST, str(APP), mode],
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) as parent:
            try:
                with selectors.DefaultSelector() as events:
                    events.register(parent.stdout, selectors.EVENT_READ)
                    self.assertTrue(events.select(8), "camera test process never received frames")
                ids = tuple(map(int, parent.stdout.readline().split()))
                self.assertEqual(len(ids), 2)
                if mode == "term":
                    self.assertEqual(parent.stdout.readline().strip(), "READY")
                    parent.send_signal(signal.SIGTERM)
                else:
                    parent.kill()
                output, diagnostic = parent.communicate(timeout=8)
                if mode == "term":
                    self.assertEqual(parent.returncode, 0, diagnostic)
                    self.assertIn("CLOSED", output)
                else:
                    self.assertEqual(parent.returncode, -signal.SIGKILL, diagnostic)
                for decoder in ids:
                    deadline = time.monotonic() + 4
                    while time.monotonic() < deadline:
                        try:
                            state = Path(f"/proc/{decoder}/stat").read_text().rsplit(")", 1)[1].split()[0]
                        except FileNotFoundError:
                            break
                        if state in {"Z", "X"}:  # adopted zombie, no camera descriptor
                            break
                        time.sleep(.03)
                    else:
                        self.fail(f"decoder {decoder} survived camera exit")
            finally:
                if parent.poll() is None:
                    parent.kill()

    def test_forced_parent_exit_kills_two_live_decoders(self):
        self.run_lifetime("kill")

    @unittest.skipUnless(os.environ.get("DISPLAY"), "needs Tk display")
    def test_sigterm_runs_orderly_tk_close_and_reaps_decoders(self):
        self.run_lifetime("term")


@unittest.skipUnless(os.environ.get("DISPLAY") and shutil.which("ffmpeg"), "needs Tk display and FFmpeg")
class CameraIntegration(unittest.TestCase):
    def pump(self, root, condition, timeout=9):
        until = time.monotonic() + timeout
        while not condition() and time.monotonic() < until:
            root.update()
            time.sleep(0.03)
        self.assertTrue(condition())

    def test_two_live_tk_tiles_capture_selection_and_stop_independently(self):
        def command(executable, source, width, height):
            color = "red" if source.address == "/dev/video0" else "blue"
            return [executable, "-nostdin", "-hide_banner", "-loglevel", "error", "-re",
                    "-f", "lavfi", "-i", f"color={color}:s={width}x{height}:r=10", "-threads", "1",
                    "-pix_fmt", "rgb24", "-c:v", "rawvideo", "-f", "rawvideo", "pipe:1"]
        local = [camera.Source("local", "/dev/video0", "Built-in", "Test V4L2"),
                 camera.Source("local", "/dev/video1", "USB", "Test UVC")]
        with tempfile.TemporaryDirectory() as sd, patch.object(camera, "ffmpeg_command", command), \
                patch.object(camera, "configured_output", side_effect=lambda: Path(sd)), \
                patch.object(camera, "open_sd_output", test_mount_open):
            root = tk.Tk()
            app = camera.Camera(root, discover=lambda: local)
            try:
                root.update()
                self.assertTrue(all(f.preview is None for f in app.feeds))
                app.start.invoke()
                app.feed_buttons[1].invoke()
                app.select(1)
                app.start.invoke()
                self.pump(root, lambda: all(f.frame is not None for f in app.feeds))
                self.assertGreater(app.feeds[0].frame[0], 240)
                self.assertGreater(app.feeds[1].frame[2], 240)
                self.assertIsNotNone(app.feeds[0].image)
                self.assertIsNotNone(app.feeds[1].image)
                app.capture.invoke()
                self.pump(root, lambda: bool(list(Path(sd).glob("Camera_*.png"))))
                self.assertIsNone(app.feeds[0].preview.process.poll())
                stopped = app.feeds[1].preview.process
                app.start.invoke()
                self.pump(root, lambda: stopped.poll() is not None)
                self.assertIsNone(app.feeds[0].preview.process.poll())
                self.assertIsNone(app.feeds[1].preview)
                app.network_tab.invoke()
                app.show_keys()
                app.type_key("rtsp://")
                app.type_key("192.168.1.42/camera")
                self.assertEqual(app.entry_var.get(), "rtsp://192.168.1.42/camera")
                app.hide_keys()
            finally:
                app.close()

    def test_rotation_switches_live_source_but_never_autostarts(self):
        local = [camera.Source("local", f"/dev/video{i}", name) for i, name in enumerate(("Rear", "Front"))]

        def command(executable, source, width, height):
            return [executable, "-loglevel", "error", "-re", "-f", "lavfi", "-i",
                    f"color=red:s={width}x{height}:r=10", "-threads", "1",
                    "-pix_fmt", "rgb24", "-f", "rawvideo", "pipe:1"]
        with patch.object(camera, "ffmpeg_command", command):
            root = tk.Tk()
            app = camera.Camera(root, discover=lambda: local)
            try:
                root.update()
                app.rotate.invoke()
                self.assertIsNone(app.selected.preview)
                self.assertEqual(app.index, 1)
                app.start.invoke()
                self.pump(root, lambda: app.selected.frame is not None)
                previous = app.selected.preview.process
                app.rotate.invoke()
                self.pump(root, lambda: app.selected.frame is not None)
                self.assertIsNotNone(previous.poll())
                self.assertEqual(app.selected.source, local[0])
                self.assertIsNone(app.feeds[1].preview)
            finally:
                app.close()

    def test_no_sd_disables_snapshot_and_preserves_preview_controls(self):
        with patch.dict(os.environ, {"DIAMOND_CAMERA_OUTPUT": ""}):
            root = tk.Tk()
            app = camera.Camera(root, discover=lambda: [camera.Source("local", "/dev/video0", "Test")])
            try:
                root.update()
                self.assertEqual(app.capture.cget("state"), "disabled")
                self.assertEqual(app.start.cget("state"), "normal")
                self.assertIsNone(app.output)
            finally:
                app.close()


if __name__ == "__main__":
    unittest.main()
