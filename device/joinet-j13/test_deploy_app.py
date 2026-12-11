# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

spec = importlib.util.spec_from_file_location("j13_deploy_app", Path(__file__).with_name("deploy-app.py"))
app = importlib.util.module_from_spec(spec)
spec.loader.exec_module(app)


class StockDeployment(unittest.TestCase):
    def fake(self, identity=True, pid_logs=True):
        calls = []
        def invoke(*args, **kwargs):
            calls.append(args)
            if args[:2] == ("shell", "getprop"):
                return app.diagnostics.EXPECTED[args[2]] if identity else "wrong"
            if args == ("shell", "cat", "/proc/sys/kernel/osrelease"):
                return "3.4.0+"
            if args[:2] == ("install", "-r"):
                return "Success"
            if args[:3] == ("shell", "am", "start"):
                return "Status: ok"
            if args[:3] == ("shell", "am", "force-stop"):
                return ""
            if args == ("shell", "ps"):
                return "USER PID PPID NAME\nu0_a1 42 1 com.example.app\nu0_a2 43 1 com.other.app\n"
            if args == ("logcat", "--help"):
                return " --pid=<pid>" if pid_logs else "Usage: logcat -d"
            if args[:2] == ("logcat", "--pid=42"):
                return "app fixture output"
            raise AssertionError(args)
        return invoke,calls

    def test_identity_gates_stock_install_and_no_mac_put(self):
        call,calls=self.fake(identity=False)
        with self.assertRaisesRegex(app.DeploymentError,"identity mismatch"):
            app.operation(call,"install","does-not-matter.apk")
        self.assertFalse(any(row[0]=="install" for row in calls))
        with tempfile.TemporaryDirectory() as tmp:
            apk=Path(tmp)/"Example.apk"
            apk.write_bytes(b"fixture")
            call,calls=self.fake()
            self.assertEqual(app.operation(call,"install",str(apk)),"Success")
            self.assertIn(("install","-r",str(apk)),calls)

    def test_controls_target_one_package_and_logs_are_pid_scoped(self):
        call,calls=self.fake()
        package="com.example.app"
        self.assertEqual(app.operation(call,"run",package),"Status: ok")
        self.assertEqual(json.loads(app.operation(call,"app-status",package))["pids"],[42])
        self.assertEqual(app.operation(call,"logs",package),"app fixture output")
        self.assertEqual(app.operation(call,"stop",package),"Stopped com.example.app")
        self.assertNotIn(("logcat","-d"),calls)
        with self.assertRaisesRegex(app.DeploymentError,"package ID"):
            app.operation(call,"stop","com.example/app")
        call,calls=self.fake(pid_logs=False)
        with self.assertRaisesRegex(app.DeploymentError,"cannot isolate"):
            app.operation(call,"logs",package)
        self.assertEqual([row for row in calls if row[0]=="logcat"],[("logcat","--help")])


if __name__ == "__main__":
    unittest.main()
