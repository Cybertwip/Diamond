# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Pair using diamond-debug, then hand its virtual USB port to the Rust client."""
import os
from pathlib import Path
import subprocess
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "device/j36-ultra/tests"))
import test_debug_bridge


class StreamGadget(test_debug_bridge.BridgeTest):
    def test_stream_key(self):
        (self.base / "panel").write_bytes(b"\xe0\x07" * (640 * 480))
        subprocess.run([sys.argv[1], "--exact", "usb::tests::linux_usb_service", "--nocapture"],
                       env=dict(os.environ, DIAMOND_STREAM_TEST_PTY=self.port),
                       timeout=15, check=True)


if __name__ == "__main__":
    result = unittest.TextTestRunner().run(unittest.TestSuite([StreamGadget("test_stream_key")]))
    sys.exit(not result.wasSuccessful())
