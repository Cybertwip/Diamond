"""Native J36 boot-chord and volatile BROM-request tests, without device access."""
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

BOARD = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BOARD))
import generate_dts


class BootDownload(unittest.TestCase):
    def test_real_board_has_independent_volume_matrix_bits(self):
        dts = generate_dts.generate(generate_dts.read_sources(BOARD / "mvii-board"))
        words = re.search(r"j36,matrix-key-map = <([^>]+)>", dts)[1].split()
        mapping = dict(zip(*[iter(int(x, 0) for x in words)] * 2))
        self.assertEqual(mapping[27], 114)
        self.assertEqual(mapping[28], 115)
        watchdog = re.search(r"watchdog: watchdog@10007000 \{(.*?)\};", dts, re.S)[1]
        self.assertIn('reg = <0x10007000 0x100>, <0x10002000 0x100>', watchdog)
        self.assertIn('reg-names = "watchdog", "boot-misc"', watchdog)
        self.assertIn('j36,bootrom-restart;', watchdog)

    def test_brom_transaction_and_original_boot_intents(self):
        with tempfile.TemporaryDirectory() as tmp:
            binary = Path(tmp) / "boot-brom-tests"
            subprocess.run([os.environ.get("CC", "cc"), "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
                            "-I", str(BOARD / "linux"), str(BOARD / "tests/boot_brom.c"), "-o", str(binary)], check=True)
            subprocess.run([binary], check=True)

    @unittest.skipUnless(os.environ.get("RUSTC") or shutil.which("rustc"), "Rust compiler required")
    def test_shared_chord_and_evdev_boundaries(self):
        with tempfile.TemporaryDirectory() as tmp:
            binary = Path(tmp) / "boot-key-tests"
            subprocess.run([os.environ.get("RUSTC", "rustc"), "--edition=2021", "--test", "-D", "warnings",
                            str(BOARD / "rust/src/boot_download.rs"), "-o", str(binary)], check=True)
            subprocess.run([binary], check=True)

    def test_init_fallback_precedes_every_writable_runtime_path(self):
        source = (BOARD / "rust/src/bin/init.rs").read_text()
        main = source[source.index("fn main() {"):]
        modules = main.index('load_modules("/boot-input-modules", true)')
        check = main.index('boot_download::check(recovering_runtime,')
        self.assertLess(modules, check)
        for later in ('update::boot(&mut splash)', 'monitor_gadget_connection()', 'userdata::prepare(', 'find_dashboard('):
            self.assertLess(check, main.index(later), later)

    def test_ram64_starts_after_boot_keys_before_dashboard_media_selection(self):
        source = (BOARD / "rust/src/bin/init.rs").read_text()
        main = source[source.index("fn main() {"):]
        setup = main.index("zram::setup(false)")
        self.assertLess(main.index("boot_download::check("), setup)
        # Flash-only boots can stay in the media discovery loop indefinitely.
        self.assertLess(setup, main.index('boot_option("diamond.boot_only=1")'))
        self.assertLess(setup, main.index("find_dashboard("))
        self.assertLess(setup, main.index("Command::new(layout::DASHBOARD)"))


if __name__ == "__main__":
    unittest.main()
