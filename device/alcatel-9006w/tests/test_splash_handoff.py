# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Execute the real init launch block with a temporary animator, never hardware."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest


INIT = Path(__file__).resolve().parents[1] / "runtime/init"


class SplashHandoff(unittest.TestCase):
    def run_launch(self, behavior, *, enabled="on", executable=True, external_root="", charge_only="0"):
        source = INIT.read_text()
        start = source.index("# Start the prepared-frame spinner")
        end = source.index("# Observe native physical volume switches", start)
        launch = source[start:end]
        with tempfile.TemporaryDirectory(prefix="diamond-splash-handoff-") as temporary:
            root = Path(temporary)
            runtime = root / "run"
            (runtime / "diagnostics").mkdir(parents=True)
            animator = root / "dashboard"
            animator.write_text("""#!/bin/sh
cat "$HANDOFF_RUN/diamond-splash-release" >"$HANDOFF_RUN/observed-before-start"
if [ -f "$HANDOFF_RUN/diamond-charge-park" ]; then
    cat "$HANDOFF_RUN/diamond-charge-park" >"$HANDOFF_RUN/observed-park"
fi
printf '%s\\n' "$@" >"$HANDOFF_RUN/animator-args"
case "$HANDOFF_BEHAVIOR" in
    confirmed|unconfirmed) printf '%s\\n' "$HANDOFF_BEHAVIOR" >"$HANDOFF_RUN/diamond-splash-release" ;;
    crash) exit 1 ;;
esac
""")
            animator.chmod(0o755 if executable else 0o644)
            launch = launch.replace("/opt/diamond/bin/dashboard", str(animator))
            launch = launch.replace("/run/", str(runtime) + "/")
            script = 'diamond_ui=$HANDOFF_UI\ncharge_only=$HANDOFF_CHARGE_ONLY\ndiamond_root=$HANDOFF_ROOT\ndiamond_rotation=270\n' + launch + "\nwait\n"
            env = dict(os.environ, HANDOFF_RUN=str(runtime), HANDOFF_BEHAVIOR=behavior,
                       HANDOFF_UI=enabled, HANDOFF_ROOT=external_root, HANDOFF_CHARGE_ONLY=charge_only)
            result = subprocess.run(["sh", "-c", script], env=env, capture_output=True,
                                    text=True, timeout=5)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            return {path.name: path.read_text() for path in runtime.iterdir() if path.is_file()}

    def test_pending_is_established_before_animator_can_run(self):
        result = self.run_launch("confirmed")
        self.assertNotIn("observed-park", result)
        self.assertEqual(result["observed-before-start"], "pending\n")
        self.assertEqual(result["animator-args"].splitlines(), ["--boot-splash", "--rotation", "270"])
        self.assertEqual(result["diamond-splash-release"], "confirmed\n")

    def test_charger_wake_parks_the_same_presenter_before_its_first_frame(self):
        result = self.run_launch("confirmed", charge_only="1")
        self.assertEqual(result["observed-park"], "active\n")
        self.assertEqual(result["observed-before-start"], "pending\n")
        self.assertEqual(result["animator-args"].splitlines(), ["--boot-splash", "--rotation", "270"])

    def test_reaped_cpu_only_animator_can_release_without_gpu_restoration(self):
        for behavior in ("crash", "no-ack", "unconfirmed"):
            with self.subTest(behavior=behavior):
                result = self.run_launch(behavior)
                self.assertEqual(result["observed-before-start"], "pending\n")
                self.assertEqual(result["diamond-splash-release"], "unconfirmed\n" if behavior == "unconfirmed" else "cpu-exited\n")

    def test_dashboard_prepares_then_releases_then_commits_before_starting_clients(self):
        ui = (INIT.parents[2] / "common/diamond-ui/ui.rs").read_text().split("fn run_live(options:", 1)[1]
        live_start = ui.split("    loop {", 1)[0]
        ordered = (
            "Framebuffer::open_for_splash", "render(&mut screen", "boot_animation::request_handoff()?",
            "framebuffer.take_console()?", "present_frame(&mut framebuffer", 'startup_stage("first-frame-committed")',
            "phone_notifications::Client::new()", "native_wifi::Client::new()", "input::Input::new(",
        )
        positions = [live_start.index(item) for item in ordered]
        self.assertEqual(positions, sorted(positions))
        self.assertIn("ready&&splash_released&&app.auto_rotate", ui)
        animator = (INIT.parents[2] / "common/diamond-ui/boot_animation.rs").read_text()
        run = animator.split("pub fn run(rotation:", 1)[1].split("#[cfg(test)]", 1)[0]
        self.assertNotIn("Gpu::open", run)
        self.assertIn("if retire_requested()", run)
        self.assertIn("HANDOFF_TIMEOUT: Duration = Duration::from_secs(12)", animator)

    def test_unlaunched_animator_does_not_leave_dashboard_waiting(self):
        for options in ({"enabled": "off"}, {"executable": False}, {"external_root": "/external"}, {"charge_only": "1", "enabled": "off"}):
            with self.subTest(options=options):
                result = self.run_launch("confirmed", **options)
                self.assertEqual(result["diamond-splash-release"], "not-started\n")
                self.assertNotIn("observed-before-start", result)


if __name__ == "__main__":
    unittest.main()
