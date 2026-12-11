import importlib.util
from pathlib import Path
import subprocess
import tempfile
import unittest

SOURCE = Path(__file__).resolve().parents[1] / "device/alcatel-9006w/fastboot-partitions.py"
SPEC = importlib.util.spec_from_file_location("fastboot_partitions", SOURCE)
M = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(M)


class Device:
    def __init__(self):
        self.commands = []
        self.product = "9006W"
        self.unlocked = "yes"
        self.size = "0x180000"
        self.serials = "test123\tfastboot\n"
        self.fail_fetch = False
        self.short_fetch = False
        self.fail_erase = False

    def __call__(self, args, **kwargs):
        self.commands.append(args)
        command = args[1:] if args[1] != "-s" else args[3:]
        verb = command[0]
        if verb == "devices":
            return subprocess.CompletedProcess(args, 0, self.serials, "")
        if verb == "getvar":
            name = command[1]
            value = self.product if name == "product" else self.unlocked if name == "unlocked" else self.size
            return subprocess.CompletedProcess(args, 0, "", f"{name}: {value}\nFinished. Total time: 0.001s\n")
        if verb == "fetch":
            if self.fail_fetch:
                return subprocess.CompletedProcess(args, 1, "", "FAILED")
            Path(command[2]).write_bytes(b"a" * (1 if self.short_fetch else M.PARTITIONS[command[1]]))
        if verb == "erase" and self.fail_erase:
            return subprocess.CompletedProcess(args, 1, "", "FAILED")
        return subprocess.CompletedProcess(args, 0, "OKAY", "")

    @property
    def erases(self):
        return [c[4] for c in self.commands if len(c)>4 and c[3] == "erase"]


class Tests(unittest.TestCase):
    def setUp(self):
        self.dev = Device()
        self.fb = M.Fastboot("fastboot", "test123", self.dev)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def run_erase(self, names=("modemst1", "modemst2"), confirm=M.CONFIRMATION):
        return M.maintain(self.fb,"erase",names,self.tmp.name,confirm)

    def test_inspect_is_read_only(self):
        self.assertEqual(M.maintain(self.fb,"inspect")["partitions"], M.PARTITIONS)
        self.assertFalse(any("fetch" in c or "erase" in c for c in self.dev.commands))

    def test_fresh_backups_before_erase(self):
        r = self.run_erase()
        self.assertEqual(self.dev.erases, ["modemst1","modemst2"])
        first = next(i for i,c in enumerate(self.dev.commands) if "erase" in c)
        self.assertEqual(sum("fetch" in c for c in self.dev.commands[:first]), 2)
        self.assertEqual(set(r["backup_records"]),set(M.PARTITIONS))
        self.assertFalse(r["post_erase_readback_verified"])
        self.assertTrue((Path(r["backup"])/"backup.json").is_file())

    def test_single_partition_backs_up_both(self):
        r=self.run_erase(("modemst2",))
        self.assertEqual(self.dev.erases,["modemst2"])
        self.assertEqual(set(r["backup_records"]),set(M.PARTITIONS))

    def test_rejects_missing_or_wrong_confirmation_and_other_partitions(self):
        for names, confirm in [((),M.CONFIRMATION),(("simlock",),M.CONFIRMATION),(("modemst1","modemst1"),M.CONFIRMATION),(("modemst1",),"yes")]:
            with self.subTest(names=names,confirm=confirm), self.assertRaises(M.MaintenanceError):
                self.run_erase(names,confirm)
        self.assertFalse(self.dev.erases)

    def test_rejects_wrong_device_locked_bad_geometry_or_multiple_devices(self):
        for attribute, value in [("product","msm8916"),("unlocked","no"),("size","0x100"),("serials","test123\tfastboot\nother\tfastboot\n")]:
            original=getattr(self.dev,attribute)
            setattr(self.dev,attribute,value)
            with self.subTest(attribute=attribute), self.assertRaises(M.MaintenanceError):
                self.run_erase()
            setattr(self.dev,attribute,original)
        self.assertFalse(self.dev.erases)

    def test_fetch_unsupported_or_short_never_erases(self):
        for attr in ("fail_fetch","short_fetch"):
            setattr(self.dev,attr,True)
            with self.subTest(attr=attr), self.assertRaises(M.MaintenanceError):
                self.run_erase()
            setattr(self.dev,attr,False)
        self.assertFalse(self.dev.erases)

    def test_erase_failure_stops_without_retry(self):
        self.dev.fail_erase=True
        with self.assertRaises(M.MaintenanceError):
            self.run_erase()
        self.assertEqual(self.dev.erases,["modemst1"])


if __name__ == "__main__":
    unittest.main()
