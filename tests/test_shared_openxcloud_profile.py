"""Exercise the shared build profile without running Cargo or apt."""
import os
from pathlib import Path
import subprocess
import unittest

ROOT = Path(__file__).resolve().parents[1]
PROFILE = ROOT / "device/common/openxcloud-profile.sh"

class SharedOpenXCloudProfile(unittest.TestCase):
    def execute(self, mode=None, profile=True):
        env = {k: v for k,v in os.environ.items() if not k.startswith("CARGO_PROFILE_RELEASE_") and k not in ("CARGO_TARGET_DIR", "DIAMOND_OPENXCLOUD_FAST_DEV")}
        if mode is not None:
            env["DIAMOND_OPENXCLOUD_FAST_DEV"] = mode
        if profile:
            command = '''source "$1"; diamond_openxcloud_profile /test/cache || exit $?; printf '%s|%s|%s|%s|%s|%s\\n' "$CARGO_TARGET_DIR" "${CARGO_PROFILE_RELEASE_OPT_LEVEL-}" "${CARGO_PROFILE_RELEASE_LTO-}" "${CARGO_PROFILE_RELEASE_CODEGEN_UNITS-}" "${CARGO_PROFILE_RELEASE_DEBUG-}" "${CARGO_PROFILE_RELEASE_INCREMENTAL-}"'''
        else:
            command = 'source "$1"; diamond_openxcloud_target /test/cache'
        return subprocess.run(["bash", "-c", command, "test", str(PROFILE)], env=env, capture_output=True, text=True)

    def test_fast_default_and_explicit(self):
        for mode in (None, "1"):
            result=self.execute(mode)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout.splitlines()[-1], "/test/cache/target-fast-dev|2|off|16|0|true")
            self.assertEqual(self.execute(mode,False).stdout.strip(), "/test/cache/target-fast-dev")

    def test_release_preserves_original_cache(self):
        result=self.execute("0")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.splitlines()[-1], "/test/cache/target|||||")
        self.assertEqual(self.execute("0",False).stdout.strip(), "/test/cache/target")

    def test_invalid_modes_are_rejected(self):
        for mode in ("", "yes", "2"):
            self.assertEqual(self.execute(mode).returncode, 2)
            self.assertEqual(self.execute(mode,False).returncode, 2)

if __name__ == "__main__":
    unittest.main()
