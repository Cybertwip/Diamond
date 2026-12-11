# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Verify passive 9006W evidence with real legacy boot framing and fake ADB."""
import gzip
import importlib.util
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest

from test_kernel_source import fdt

BOARD = Path(__file__).resolve().parents[1]
SCRIPT = BOARD / "collect-camera-evidence.py"
spec = importlib.util.spec_from_file_location("camera_evidence", SCRIPT)
evidence = importlib.util.module_from_spec(spec)
spec.loader.exec_module(evidence)


def ints(*values):
    return struct.pack(f">{len(values)}I", *values)


def boot(pixi=True):
    marker = b"CONFIG_TCT_8X16_PIXI2_7_TMO=y" if pixi else b"CONFIG_OTHER=y"
    config = marker + b"\nCONFIG_MSMB_CAMERA=y\n# CONFIG_GC2145_POP10 is not set\n"
    kernel = bytearray(128)
    kernel[36:40] = bytes.fromhex("18286f01")
    kernel.extend(b"IKCFG_ST" + gzip.compress(config, mtime=0) + b"IKCFG_ED")
    nodes = {
        "/": {"compatible":b"alcatel,9006w\0"},
        "/soc": {},
        "/soc/gpio@1": {"phandle":ints(2), "#gpio-cells":ints(2)},
        "/soc/regulator@2": {"phandle":ints(3), "regulator-name":b"valog\0",
                             "regulator-min-microvolt":ints(2850000)},
        "/soc/cci@3": {"compatible":b"qcom,cci\0"},
        "/soc/cci@3/camera@0": {
            "compatible":b"qcom,camera\0", "reg":ints(0), "qcom,slave-id":ints(0x78,0xf0f1,0x2145),
            "qcom,mclk-23880000":b"", "gpios":ints(2,28,0), "cam_vana-supply":ints(3),
        },
        "/soc/cci@3/camera@0/port": {},
        "/soc/cci@3/camera@0/port/endpoint": {
            "remote-endpoint":ints(4),"link-frequencies":struct.pack(">Q",120000000),
        },
        "/soc/camss@4": {"status": b"disabled\0"},
        "/soc/camss@4/port": {},
        "/soc/camss@4/port/endpoint": {"phandle":ints(4)},
        "/soc/not-camera@5": {"compatible": b"qcom,unrelated\0"},
    }
    blob = fdt(nodes)
    table_end = 12 + 40 * 2
    qcdt = b"QCDT" + struct.pack("<II",3,2)
    for board_id in (8,9):
        qcdt += struct.pack("<10I",206,board_id,0,0,0,0,0,0,table_end,len(blob))
    qcdt += blob
    header=bytearray(2048)
    header[:8]=b"ANDROID!"
    struct.pack_into("<10I",header,8,len(kernel),0x80008000,1,0x81000000,0,0,0x80000100,2048,len(qcdt),0)
    return bytes(header) + kernel.ljust(2048,b"\0") + b"X".ljust(2048,b"\0") + qcdt


class CameraEvidence(unittest.TestCase):
    def test_real_offline_entrypoint_preserves_stock_and_resolves_camera_graph(self):
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/"stock.img"
            original=boot()
            path.write_bytes(original)
            cmd = subprocess.run([sys.executable,str(SCRIPT),"--boot",str(path)], check=True,capture_output=True)
            self.assertEqual(path.read_bytes(),original)
        report=json.loads(cmd.stdout)
        self.assertFalse(report["camera_opened"])
        findings=report["stock_boot"]
        self.assertFalse(findings["matches_reference_stock_boot"])
        self.assertIn("# CONFIG_GC2145_POP10 is not set",findings["kernel_options"])
        self.assertEqual(len(findings["variants"]),1)
        self.assertEqual(len(findings["variants"][0]["selection_ids"]),2)
        nodes={n["path"]:n for n in findings["variants"][0]["nodes"]}
        self.assertNotIn("/soc/not-camera@5",nodes)
        entry="/soc/cci@3/camera@0"
        props=nodes[entry]["properties"]
        self.assertEqual(props["qcom,slave-id"],[0x78,0xf0f1,0x2145])
        self.assertTrue(props["qcom,mclk-23880000"])
        self.assertEqual(props["gpios"],[{"provider":"/soc/gpio@1","arguments":[28,0]}])
        self.assertEqual(props["cam_vana-supply"][0]["min_microvolt"],[2850000])
        endpoint=nodes[f"{entry}/port/endpoint"]["properties"]
        self.assertEqual(endpoint["link-frequencies"],[120000000])
        self.assertEqual(endpoint["remote-endpoint"][0]["provider"],"/soc/camss@4/port/endpoint")
        self.assertFalse(nodes["/soc/camss@4/port/endpoint"]["enabled"])

    def test_declines_wrong_stock_model_or_oversized_live_output(self):
        with self.assertRaisesRegex(ValueError,"Pixi2_7_TMO"):
            evidence.inspect_boot(boot(False))
        with self.assertRaisesRegex(ValueError,"Pixi2_7_TMO"):
            evidence.parse_live(b"model\twrong device\nvideo\tv4l-subdev0\tgc2145\t\n")
        with self.assertRaisesRegex(ValueError,"size limit"):
            evidence.parse_live(b"x" * (evidence.LIVE_LIMIT+1))

    def test_actual_cli_calls_only_fixed_passive_adb_reader(self):
        with tempfile.TemporaryDirectory() as directory:
            adb=Path(directory)/"adb"
            adb.write_text("""#!/bin/sh
[ "$#" -eq 2 ] && [ "$1" = shell ] || exit 1
case "$2" in *'/sys/class/video4linux/v4l-subdev'*) ;; *) exit 1;; esac
printf 'model\t9006W\r\ndevice\tpixi2_7_tmo\r\n'
printf 'video\tv4l-subdev9\tgc2145_pop10\t/proc/device-tree/soc/camera@0\r\n'
printf 'video\tvideo0\tmsm-camera\t\r\n'
printf 'video\tdebug\tbad, ignored\t\r\n'
""")
            adb.chmod(0o755)
            env=dict(os.environ,PATH=directory+os.pathsep+os.environ["PATH"])
            result=subprocess.run([sys.executable,str(SCRIPT),"--adb"],check=True,capture_output=True,env=env)
        live=json.loads(result.stdout)["stock_live"]
        self.assertEqual(len(live["video4linux_sysfs"]),2)
        self.assertTrue(live["video4linux_sysfs"][0]["sensor_name_candidate"])
        self.assertFalse(live["video4linux_sysfs"][1]["sensor_name_candidate"])

    def test_wrong_path_or_duplicate_phandle_is_never_interpreted(self):
        with self.assertRaisesRegex(ValueError,"ambiguous"):
            evidence.graph({"/gpio": {"phandle":ints(9)}, "/camera": {"phandle":ints(9)}})
        self.assertEqual(evidence.references({"/camera":{}},{}, "gpios", ints(1,2,3)),
                         [{"unresolved_cells":[1,2,3]}])
        with tempfile.TemporaryDirectory() as directory:
            link=Path(directory)/"begin"
            link.symlink_to(Path(directory)/"target")
            with self.assertRaises(OSError):
                evidence.read_boot(link)
