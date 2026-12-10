# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Execute the real init launch block with a temporary animator, never hardware."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest


INIT = Path(__file__).resolve().parents[1] / "runtime/init"


class SplashHandoff(unittest.TestCase):
    def run_launch(self, behavior, *, enabled="on", executable=True, external_root=""):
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
cat "$HANDOFF_RUN/mixos-splash-release" >"$HANDOFF_RUN/observed-before-start"
printf '%s\\n' "$@" >"$HANDOFF_RUN/animator-args"
case "$HANDOFF_BEHAVIOR" in
    confirmed|unconfirmed) printf '%s\\n' "$HANDOFF_BEHAVIOR" >"$HANDOFF_RUN/mixos-splash-release" ;;
    crash) exit 1 ;;
esac
""")
            animator.chmod(0o755 if executable else 0o644)
            launch = launch.replace("/opt/mixos/bin/dashboard", str(animator))
            launch = launch.replace("/run/", str(runtime) + "/")
            script = 'mixos_ui=$HANDOFF_UI\nmixos_root=$HANDOFF_ROOT\nmixos_rotation=270\n' + launch + "\nwait\n"
            env = dict(os.environ, HANDOFF_RUN=str(runtime), HANDOFF_BEHAVIOR=behavior,
                       HANDOFF_UI=enabled, HANDOFF_ROOT=external_root)
            result = subprocess.run(["sh", "-c", script], env=env, capture_output=True,
                                    text=True, timeout=5)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            return {path.name: path.read_text() for path in runtime.iterdir() if path.is_file()}

    def test_pending_is_established_before_animator_can_run(self):
        result = self.run_launch("confirmed")
        self.assertEqual(result["observed-before-start"], "pending\n")
        self.assertEqual(result["animator-args"].splitlines(), ["--boot-splash", "--rotation", "270"])
        self.assertEqual(result["mixos-splash-release"], "confirmed\n")

    def test_exit_without_explicit_restoration_acknowledgement_is_unconfirmed(self):
        for behavior in ("crash", "no-ack", "unconfirmed"):
            with self.subTest(behavior=behavior):
                result = self.run_launch(behavior)
                self.assertEqual(result["observed-before-start"], "pending\n")
                self.assertEqual(result["mixos-splash-release"], "unconfirmed\n")

    def test_unlaunched_animator_does_not_leave_dashboard_waiting(self):
        for options in ({"enabled": "off"}, {"executable": False}, {"external_root": "/external"}):
            with self.subTest(options=options):
                result = self.run_launch("confirmed", **options)
                self.assertEqual(result["mixos-splash-release"], "not-started\n")
                self.assertNotIn("observed-before-start", result)


if __name__ == "__main__":
    unittest.main()
